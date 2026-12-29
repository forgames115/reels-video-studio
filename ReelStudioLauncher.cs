using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

internal static class ReelStudioLauncher {
    [STAThread] static void Main() {
        try {
            var root = @"__APP_ROOT__";
            var python = @"__PYTHONW__";
            var app = Path.Combine(root, "server.py");
            if (!File.Exists(python) || !File.Exists(app)) throw new FileNotFoundException("ReelStudio: Python alebo server.py nie je dostupny.");
            Process.Start(new ProcessStartInfo(python, "\"" + app + "\"") { UseShellExecute=false, CreateNoWindow=true, WorkingDirectory=root });
        } catch(Exception e) { MessageBox.Show(e.Message,"ReelStudio",MessageBoxButtons.OK,MessageBoxIcon.Error); }
    }
}
