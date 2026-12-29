"""KIE.AI Seedance 2.5 multimodal. One opening image, one voice reference.

https://docs.kie.ai/market/bytedance/seedance-2-5
https://kie.ai/seedance-2-5
Image-to-video first_frame_url cannot be combined with reference_audio_urls.
The prompt designates @Image 1 as the opening shot. Audio is a reference,
not a guaranteed bit-for-bit soundtrack. Never fall back to a silent render.
"""
import json
import re
import time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import build_opener, Request

import kie_image as kie
from providers import request, NoRedirect, Rejected

MODEL = 'bytedance/seedance-2-5'
RATE = 63  # KIE credits per generated 720p second, no video input, Dec 2026 estimate.
MAX_PROMPT = 20480
MAX_AUDIO = 15_000_000
MAX_IMAGE = 30_000_000
MAX_RESULT = 256 * 1024 * 1024


class TerminalFailure(Rejected):
    """The provider explicitly closed an existing task."""


def duration(seconds):
    if type(seconds) not in (int, float) or not 4 <= seconds <= 30 or int(seconds) != seconds:
        raise Rejected('Seedance 2.5 podporuje celé sekundy od 4 do 30.')
    return int(seconds)


def quote(seconds):
    return RATE * duration(seconds)


def _audio_duration(blob):
    # Walk MPEG Layer III frames instead of trusting an extension or a guessed
    # bitrate. Works with VBR and ID3 metadata, even on PCs without FFmpeg.
    if not 0 < len(blob) <= MAX_AUDIO:
        raise Rejected('Vyber neprázdny MP3 súbor do 15 MB.')
    invalid = 'Súbor nie je platná nahrávka MP3. Skús ju znova exportovať.'
    i, end = 0, len(blob)
    if blob.startswith(b'ID3'):
        if end < 10 or any(n >= 128 for n in blob[6:10]):
            raise Rejected(invalid)
        i = 10 + sum(n << shift for n, shift in zip(blob[6:10], (21, 14, 7, 0)))
        if blob[3] == 4 and blob[5] & 16:
            i += 10
    if blob[-128:-125] == b'TAG':
        end -= 128
    if blob[end-32:end-24] == b'APETAGEX':
        end -= int.from_bytes(blob[end-20:end-16], 'little')
    samples = rate = frames = 0
    while i + 4 <= end:
        if blob[i] == 0 and not any(blob[i:end]):
            i = end
            break
        a, b, c, _ = blob[i:i+4]
        version = (b >> 3) & 3
        br, freq = c >> 4, (c >> 2) & 3
        if a != 255 or b & 0xE6 != 0xE2 or version == 1 or br in (0, 15) or freq == 3:
            raise Rejected(invalid)
        sample_rate = (44100, 48000, 32000)[freq] // {3:1, 2:2, 0:4}[version]
        if rate and rate != sample_rate:
            raise Rejected(invalid)
        rate = sample_rate
        rates = ((32,40,48,56,64,80,96,112,128,160,192,224,256,320) if version == 3
                 else (8,16,24,32,40,48,56,64,80,96,112,128,144,160))
        count = 1152 if version == 3 else 576
        size = count * rates[br-1] * 1000 // (8 * rate) + ((c >> 1) & 1)
        # Xing/Info is an optional header frame rather than extra audio.
        if frames or not any(marker in blob[i+4:i+46] for marker in (b'Xing', b'Info')):
            samples += count
        frames += 1
        i += size
    if frames < 2 or i != end:
        raise Rejected(invalid)
    # Encoders append a short fractional frame and priming samples.
    if samples < 2 * rate:
        raise Rejected("MP3 pre Seedance musí mať aspoň 2 sekundy.")
    if samples > 30 * rate + 2304:
        raise Rejected('MP3 pre Seedance môže mať najviac 30 sekúnd.')
    return min(30., samples / rate)


def _read_audio(path):
    with Path(path).open('rb') as f:
        return f.read(MAX_AUDIO+1)


def validate_audio(path):
    return _audio_duration(_read_audio(path))


def require_prompt(text):
    if not isinstance(text, str) or not text.strip() or len(text.encode('utf-16-le')) // 2 > MAX_PROMPT:
        raise Rejected('Seedance potrebuje zadanie do 20 480 znakov. Text sa neskrátil.')
    tags = {(kind.lower(), idx) for kind,idx in re.findall(r'(?<![a-zA-Z])@?(Image|Audio|Video)[ _]*(\d+)\b', text, re.I)}
    if tags != {('image','1'), ('audio','1')} or not all(t in text for t in ('@Image 1','@Audio 1')):
        raise Rejected('Zadanie má používať iba @Image 1 a @Audio 1. Skontroluj obe referencie.')


def payload(image_url, audio_url, text, seconds):
    require_prompt(text)
    if image_url == audio_url:
        raise Rejected('Chýba samostatná zvuková referencia.')
    return {'model': MODEL, 'input': {
        'prompt': text,
        'reference_image_urls': [kie._url(image_url, kie.UPLOAD_HOSTS)],
        'reference_audio_urls': [kie._url(audio_url, kie.UPLOAD_HOSTS)],
        'omni_reference_task_type': 'reference',
        'generate_audio': True, 'return_last_frame': False,
        'resolution': '720p', 'aspect_ratio': '9:16',
        'duration': duration(seconds), 'output_format': 'mp4',
    }}


def prepare(opening, audio, text, seconds, key, stop=lambda:None):
    """Validate both references before either upload. Never create a video here."""
    require_prompt(text)
    duration(seconds)
    headers = kie._headers(key)
    stop()
    blob = _read_audio(audio)
    _audio_duration(blob)
    opening = Path(opening)
    if not 0 < opening.stat().st_size <= MAX_IMAGE:
        raise Rejected('Vyber úvodnú fotografiu do 30 MB.')
    image_url = kie._upload(opening, headers)
    stop()
    audio_url = kie._upload_media(blob, 'audio/mpeg', '.mp3', headers, 'audio/reelstudio', 90)
    stop()
    return payload(image_url, audio_url, text, seconds)


def submit(body, key):
    """Exactly one createTask call. Treat any ambiguous response as uncertain."""
    headers = kie._headers(key)
    try:
        data = body['input']
        expected = payload(data['reference_image_urls'][0], data['reference_audio_urls'][0],
                           data['prompt'], data['duration'])
        if body != expected or data['generate_audio'] is not True:
            raise Rejected('Zmenené parametre videa. Nič sa neodoslalo.')
    except (TypeError, KeyError, IndexError):
        raise Rejected('Chýba obrázok, MP3 alebo text. Nič sa neodoslalo.') from None
    uncertain = 'KIE.AI nepotvrdilo odoslanie Seedance. Skontroluj históriu KIE.AI, neopakuj generovanie.'
    try:
        reply = request(kie.API+'createTask', body, headers, timeout=45)
    except Rejected as exc:
        if re.search(r'HTTP (400|401|402|403|422|429)\b', str(exc)):
            raise
        raise RuntimeError(uncertain) from None
    except Exception:
        raise RuntimeError(uncertain) from None
    result = reply.get('data') if isinstance(reply, dict) else None
    task = result.get('taskId') if isinstance(result, dict) else None
    code = reply.get('code') if isinstance(reply, dict) else None
    if not task and code in (400,401,402,403,422,429):
        raise Rejected(f'KIE.AI odmietlo požiadavku Seedance (kód {code}).')
    if code != 200 or not isinstance(task,str) or not kie.TASK_ID.fullmatch(task):
        raise RuntimeError(uncertain)
    return task


def download(url):
    try:
        kie._url(url, kie.DOWNLOAD_HOSTS)
    except Rejected:
        raise RuntimeError('KIE.AI nevrátilo dôveryhodnú adresu MP4.') from None
    with build_opener(NoRedirect).open(Request(url), timeout=120) as response:
        blob = response.read(MAX_RESULT+1)
        length = response.headers.get('Content-Length')
    if len(blob)>MAX_RESULT or len(blob)<32 or blob[4:8]!=b'ftyp' or (length and str(len(blob)) != length):
        raise RuntimeError('Seedance nevrátilo úplné MP4. Skús znovu stiahnuť existujúci výsledok.')
    return blob


def check(task, key):
    """One read of an existing task. Returns (state, bytes or None)."""
    if not isinstance(task, str) or not kie.TASK_ID.fullmatch(task):
        raise Rejected('Neplatné ID Seedance.')
    reply = request(kie.API+'recordInfo?'+urlencode({'taskId':task}), headers=kie._headers(key), timeout=30)
    data = reply.get('data') if isinstance(reply, dict) else None
    if not isinstance(data, dict) or reply.get('code') != 200 or data.get('taskId') != task or data.get('model') != MODEL:
        raise RuntimeError('KIE.AI nepotvrdilo stav tejto úlohy Seedance.')
    state = data.get('state')
    if state == 'success':
        try:
            urls = json.loads(data.get('resultJson') or '{}')['resultUrls']
            if not isinstance(urls, list) or len(urls) != 1:
                raise ValueError()
        except (ValueError, KeyError, TypeError):
            raise RuntimeError('KIE.AI nepotvrdilo jeden výsledný súbor MP4.') from None
        return state, download(urls[0])
    if state == 'fail':
        reason = ' '.join(str(data.get('failMsg') or data.get('failCode') or 'bez dôvodu').split())[:240]
        reason = re.sub(r'https?://\S+', '[odkaz]', reason.replace(key, '[kľúč]'))
        raise TerminalFailure('Seedance ukončilo úlohu s chybou. ' + reason)
    if state not in ('waiting','queuing','generating'):
        raise RuntimeError('Neznámy stav Seedance. Over iba existujúcu úlohu.')
    return state, None


def wait(task, key, progress=lambda state:None):
    deadline = time.monotonic() + 1200
    while time.monotonic() < deadline:
        state, blob = check(task, key)
        if state == 'success':
            return blob
        progress(state)
        time.sleep(8)
    raise TimeoutError('Seedance ešte pracuje. Obnov iba stav existujúcej úlohy.')
