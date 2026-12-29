"""Make an upload-sized copy while preserving the original."""
import hashlib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

TRANSPORT_BYTES = 14_000_000  # Existing Apps Script ingestion contract.
TARGET_BYTES = 13_250_000


def valid_mp4(path):
    with path.open('rb') as handle:
        header = handle.read(12)
    return len(header) == 12 and header[4:8] == b'ftyp'


def _ffmpeg():
    root = Path(__file__).resolve().parent
    for p in (root / '.reel-ffmpeg' / 'imageio_ffmpeg' / 'binaries').glob('ffmpeg*'):
        if p.is_file() and (p.suffix == '.exe' if os.name == 'nt' else os.access(p, os.X_OK)):
            return str(p)
    return shutil.which('ffmpeg')


def upload_copy(source, duration, data):
    if not valid_mp4(source):
        raise ValueError('Zdroj sa nedá načítať ako platné MP4.')
    stat = source.stat()
    if stat.st_size <= TRANSPORT_BYTES:
        return source
    cache = data / 'bridge-video-cache'
    cache.mkdir(exist_ok=True)
    identity = f'{source.resolve()}:{stat.st_size}:{stat.st_mtime_ns}:{duration}:v1'
    dest = cache / (hashlib.sha256(identity.encode()).hexdigest() + '.mp4')
    if dest.is_file() and 12 <= dest.stat().st_size <= TARGET_BYTES and valid_mp4(dest):
        return dest
    ffmpeg = _ffmpeg()
    if not ffmpeg:
        raise ValueError('Pre väčšie video chýba prevodník FFmpeg. Pôvodný súbor zostal nedotknutý.')
    fd, filename = tempfile.mkstemp(suffix='.mp4', dir=cache)
    os.close(fd)
    temporary = Path(filename)
    try:
        # Keep display aspect ratio, full runtime and audio; cap larger images at Full HD.
        scale = (r'scale=w=min(iw\,if(gte(iw\,ih)\,1920\,1080))'
                 r':h=min(ih\,if(gte(iw\,ih)\,1080\,1920))'
                 ':force_original_aspect_ratio=decrease:force_divisible_by=2')
        for fraction in (0.90, 0.68, 0.48):
            rate = int(TARGET_BYTES * 8 / duration * fraction / 1000) - 128
            cmd = [
                ffmpeg, '-hide_banner', '-nostdin', '-loglevel', 'error', '-y',
                '-i', str(source), '-map', '0:v:0', '-map', '0:a:0?',
                '-vf', scale, '-c:v', 'libx264', '-preset', 'fast',
                '-pix_fmt', 'yuv420p', '-b:v', f'{rate}k', '-maxrate', f'{rate}k',
                '-bufsize', f'{rate}k', '-c:a', 'aac', '-b:a', '128k',
                '-movflags', '+faststart', str(temporary),
            ]
            subprocess.run(cmd, check=True, timeout=150, stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            if temporary.stat().st_size <= TARGET_BYTES and valid_mp4(temporary):
                current = source.stat()
                if (current.st_size, current.st_mtime_ns) != (stat.st_size, stat.st_mtime_ns):
                    raise ValueError('Originál sa počas prípravy zmenil. Skús pripraviť dávku znova.')
                os.replace(temporary, dest)
                return dest
    except (subprocess.SubprocessError, OSError) as exc:
        raise ValueError('Menšiu kópiu MP4 sa nepodarilo pripraviť. Originál sa nezmenil a dávka sa neodoslala.') from exc
    finally:
        temporary.unlink(missing_ok=True)
    raise ValueError('Video sa nepodarilo pripraviť na odoslanie. Originál sa nezmenil.')
