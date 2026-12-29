"""Build a per-user Windows launcher on explicit request from Settings."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
from desktop_export import desktop_directory

# Portable fallback for the suite; the standalone repository also provides the source template.
BUNDLED_LAUNCHER_TEMPLATE = 'using System;\nusing System.Diagnostics;\nusing System.IO;\nusing System.Windows.Forms;\n\ninternal static class ReelStudioLauncher {\n    [STAThread] static void Main() {\n        try {\n            var root = @"__APP_ROOT__";\n            var python = @"__PYTHONW__";\n            var app = Path.Combine(root, "server.py");\n            if (!File.Exists(python) || !File.Exists(app)) throw new FileNotFoundException("ReelStudio: Python alebo server.py nie je dostupny.");\n            Process.Start(new ProcessStartInfo(python, "\\"" + app + "\\"") { UseShellExecute=false, CreateNoWindow=true, WorkingDirectory=root });\n        } catch(Exception e) { MessageBox.Show(e.Message,"ReelStudio",MessageBoxButtons.OK,MessageBoxIcon.Error); }\n    }\n}\n'


def install():
    root = Path(__file__).resolve().parent
    desktop = desktop_directory()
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
    template = root / "ReelStudioLauncher.cs"
    code = template.read_text(encoding="utf-8") if template.is_file() else BUNDLED_LAUNCHER_TEMPLATE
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
