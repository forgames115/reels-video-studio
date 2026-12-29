"""Build a per-user Windows launcher on explicit request from Settings."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
from desktop_export import destination


def install():
    root = Path(__file__).resolve().parent
    desktop = destination().parent
    python = Path(sys.executable).with_name("pythonw.exe")
    if not python.is_file():
        raise ValueError("Chýba pythonw.exe pri aktuálnom Pythone.")
    framework = Path(os.environ["SystemRoot"]) / "Microsoft.NET"
    compiler = next((p for p in (framework / arch / "v4.0.30319" / "csc.exe"
                                 for arch in ("Framework64", "Framework")) if p.is_file()), None)
    if compiler is None:
        raise ValueError("Systémový kompilátor .NET Framework nie je dostupný.")
    target = desktop / "ReelStudio.exe"
    if target.exists():
        raise ValueError("ReelStudio.exe už je na ploche. Existujúci súbor som ponechal.")
    code = (root / "ReelStudioLauncher.cs").read_text(encoding="utf-8")
    code = code.replace("__APP_ROOT__", str(root).replace('"', '""')).replace("__PYTHONW__", str(python).replace('"', '""'))
    with tempfile.TemporaryDirectory(dir=desktop) as tmp:
        source = Path(tmp) / "ReelStudioLauncher.cs"
        source.write_text(code, encoding="utf-8-sig")
        exe = Path(tmp) / target.name
        result = subprocess.run([str(compiler), "/nologo", "/target:winexe", "/optimize+",
                                 "/reference:System.Windows.Forms.dll", "/win32icon:" + str(root / "favicon.ico"), "/out:" + str(exe), str(source)],
                                cwd=tmp, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=25)
        if result.returncode or not exe.is_file():
            raise ValueError("Zostavenie zlyhalo. " + result.stdout.decode(errors="replace")[:200])
        exe.rename(target)
    return {"path": str(target)}
