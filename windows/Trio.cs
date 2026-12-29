using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;
using Record = System.Collections.Generic.Dictionary<string, object>;

namespace Trio {
    sealed class Window : Form {
        const string Host = "trio.invalid";
        const string Page = "https://" + Host + "/index.html";
        const string OK = "{\"ok\":true}";
        const string Runtime = "https://developer.microsoft.com/microsoft-edge/webview2/";
        readonly string folder = AppDomain.CurrentDomain.BaseDirectory;
        readonly WebView2 view = new WebView2 { Dock = DockStyle.Fill };
        readonly bool smoke;
        readonly string local;
        readonly System.Windows.Forms.Timer timer = new System.Windows.Forms.Timer { Interval = 45000 };
        Backend pipe;
        bool closing, ready, busy;
        int pending;
        internal bool Passed { get; private set; }

        internal Window(string home, bool test) {
            local = home;
            smoke = test;
            Text = "Trio " + Build.Version;
            Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            Font = new Font("Microsoft YaHei UI", 9.5f);
            MinimumSize = new Size(410, 560);
            var area = Screen.PrimaryScreen.WorkingArea;
            Size = new Size(Math.Min(1380, area.Width - 38), Math.Min(900, area.Height - 58));
            StartPosition = FormStartPosition.CenterScreen;
            Controls.Add(view);
            timer.Tick += (s, e) => Fail("启动超时，请检查安装包完整性和本机可用空间。");
            Shown += Start;
        }

        static void Open(string text) {
            Uri uri;
            if (!Uri.TryCreate(text, UriKind.Absolute, out uri) || uri.Host == Host ||
                    (uri.Scheme != "https" && uri.Scheme != "http") ||
                    uri.Host.Length == 0 || uri.UserInfo.Length != 0 || uri.IsFile || uri.IsUnc) return;
            try { Process.Start(new ProcessStartInfo(uri.AbsoluteUri) { UseShellExecute = true }); }
            catch (Exception) { MessageBox.Show("无法打开系统浏览器。", "Trio"); }
        }

        void Fail(string reason) {
            if (closing) return;
            timer.Stop();
            if (!smoke) MessageBox.Show(this, reason, "Trio", MessageBoxButtons.OK, MessageBoxIcon.Error);
            Close();
        }

        async void Start(object sender, EventArgs args) {
            try {
                timer.Start();
                var root = Path.Combine(local, "Trio");
                Directory.CreateDirectory(root);
                if ((File.GetAttributes(root) & FileAttributes.ReparsePoint) != 0)
                    throw new IOException();
                pipe = new Backend(folder, local, smoke);
                var env = await CoreWebView2Environment.CreateAsync(null, Path.Combine(root, "WebView2"));
                var options = env.CreateCoreWebView2ControllerOptions();
                options.IsInPrivateModeEnabled = true;
                await view.EnsureCoreWebView2Async(env, options);
                if (closing) return;
                view.AllowExternalDrop = false;
                var web = view.CoreWebView2;
                var settings = web.Settings;
                settings.AreHostObjectsAllowed = false;
                settings.IsWebMessageEnabled = true;
                settings.AreDevToolsEnabled = false;
                settings.IsStatusBarEnabled = false;
                settings.AreBrowserAcceleratorKeysEnabled = false;
                settings.IsPasswordAutosaveEnabled = false;
                settings.IsGeneralAutofillEnabled = false;
                settings.AreDefaultContextMenusEnabled = false;
                settings.AreDefaultScriptDialogsEnabled = false;
                web.SetVirtualHostNameToFolderMapping(Host, Path.Combine(folder, @"app\web"),
                                                     CoreWebView2HostResourceAccessKind.Deny);
                web.NavigationStarting += (s, e) => {
                    if (e.Uri == Page && !ready) return;
                    e.Cancel = true;
                    if (e.IsUserInitiated && !smoke) Open(e.Uri);
                };
                web.NewWindowRequested += (s, e) => {
                    e.Handled = true;
                    if (e.IsUserInitiated && !smoke) Open(e.Uri);
                };
                web.FrameNavigationStarting += (s, e) => e.Cancel = true;
                web.PermissionRequested += (s, e) => e.State = CoreWebView2PermissionState.Deny;
                web.DownloadStarting += (s, e) => e.Cancel = true;
                web.ProcessFailed += (s, e) => {
                    if (e.ProcessFailedKind == CoreWebView2ProcessFailedKind.BrowserProcessExited ||
                        e.ProcessFailedKind == CoreWebView2ProcessFailedKind.RenderProcessExited)
                        BeginInvoke(new Action(() => Fail("本机界面已中断，请重新打开 Trio。")));
                };
                web.WebMessageReceived += (s, e) => {
                    if (closing || e.Source != Page || web.Source != Page || pending >= 64) return;
                    string raw = e.WebMessageAsJson;
                    if (raw.Length > 16000000) return;
                    // Native modal dialogs must run outside WebView2's event callback.
                    pending++;
                    BeginInvoke(new Action(() => Receive(raw)));
                };
                web.Navigate(Page);
            } catch (WebView2RuntimeNotFoundException) {
                if (!smoke && !closing && MessageBox.Show(this,
                        "未找到 Microsoft Edge WebView2 运行时。打开微软官网下载 Evergreen 运行时？",
                        "Trio", MessageBoxButtons.YesNo, MessageBoxIcon.Information) == DialogResult.Yes)
                    Open(Runtime);
                Close();
            } catch (Exception error) {
                Fail("启动失败。请完整解压 Windows x64 包，检查 WebView2 运行时、数据目录与可用空间。\n" + error.GetType().Name);
            }
        }

        async void Receive(string raw) {
            int id = 0;
            string result;
            try {
                if (closing || view.CoreWebView2.Source != Page) return;
                var envelope = Backend.Json().Deserialize<Record>(raw);
                if (!(envelope["id"] is int) || (int)envelope["id"] <= 0) return;
                id = (int)envelope["id"];
                var data = (Record)envelope["request"];
                result = await HandleRequest(Backend.Text(data, "action"), data);
            } catch (Exception) {
                result = Backend.Json().Serialize(new { error = "本机操作未完成，请检查应用文件、权限和可用空间。" });
            } finally {
                pending--;
            }
            if (closing || id == 0) return;
            try {
                if (view.CoreWebView2.Source == Page)
                    view.CoreWebView2.PostWebMessageAsJson("{\"id\":" + id.ToString(CultureInfo.InvariantCulture)
                                                          + ",\"result\":" + result + "}");
            } catch (Exception) { Fail("无法连接本机界面，请重新打开 Trio。"); }
        }

        async Task<string> HandleRequest(string action, Record data) {
            switch (action) {
                case "app-ready":
                    if (ready) return OK;
                    ready = true;
                    timer.Stop();
                    if (smoke) {
                        timer.Start();
                        await Verify();
                    }
                    return OK;
                case "sync":
                    return await pipe.Ask(data);
                case "seminar": case "codex_projects": case "theme":
                case "rename": case "archive": case "pin": case "delete":
                    if (smoke) throw new InvalidOperationException();
                    return await pipe.Ask(data);
                case "quit":
                    BeginInvoke(new Action(Close));
                    return OK;
            }
            if (smoke) throw new InvalidOperationException();
            // "windows-key" and "windows-select" are private commands assembled
            // here. A message from the renderer cannot set a key, path or hash.
            switch (action) {
                case "copy": Clipboard.SetText(Backend.Text(data, "text")); return OK;
                case "open-releases": Open("https://github.com/ustcchy/Trio/releases"); return OK;
                case "agent-console": Open("https://platform.deepseek.com/api_keys"); return OK;
                case "agent-key-status": return await Dialogs.Key(this, pipe, data, false);
            }
            if (busy) return Backend.Json().Serialize(new { error = "请先完成当前窗口的操作。" });
            busy = true;
            try {
                switch (action) {
                    case "choose-codex": case "choose-agy":
                        return await Dialogs.Select(this, pipe, action == "choose-codex");
                    case "agent-key": return await Dialogs.Key(this, pipe, data, true);
                    case "export": return Dialogs.Export(this, Backend.Text(data, "text"),
                                                         Backend.Text(data, "format") == "markdown");
                    default: return Backend.Json().Serialize(new { error = "不支持此操作。" });
                }
            } finally { busy = false; }
        }

        async Task Verify() {
            // Test the actual renderer and Python database with no account or network.
            string version = await view.CoreWebView2.ExecuteScriptAsync(
                "!document.querySelector('#meeting').hidden && document.querySelector('#m-version').textContent");
            if (version != Backend.Json().Serialize(Build.Version)) { Close(); return; }
            var json = Backend.Json();
            var created = json.Deserialize<Record>(await pipe.Ask(new { action = "seminar", op = "create" }));
            var id = Backend.Text(created, "room");
            string snapshot = await pipe.Ask(new { action = "sync", room = id, known = 0 });
            const string testBase = "https://trio.invalid/v1";
            var set = await pipe.Ask(new { action = "windows-key", op = "set", provider = "custom",
                                           @base = testBase, key = "offline-smoke-value" });
            var saved = await pipe.Ask(new { action = "windows-key", op = "status", provider = "custom",
                                             @base = testBase });
            Passed = !String.IsNullOrEmpty(id) && snapshot.Contains(id) && snapshot.Contains("\"seminar\":{")
                && set.Contains("\"saved\"") && saved.Contains("\"saved\"") && !saved.Contains("offline-smoke-value");
            Close();
        }

        protected override void OnFormClosing(FormClosingEventArgs e) {
            closing = true;
            timer.Stop();
            base.OnFormClosing(e);
        }

        protected override void Dispose(bool disposing) {
            if (disposing) {
                closing = true;
                timer.Dispose();
                if (pipe != null) pipe.Dispose();
            }
            base.Dispose(disposing);
        }
    }

    static class Program {
        [STAThread]
        static int Main(string[] args) {
            bool test = args.Length == 1 && args[0] == "--self-test";
            string home = test ? Path.Combine(Path.GetTempPath(), "Trio-check-" + Guid.NewGuid().ToString("N"))
                               : Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            if (String.IsNullOrWhiteSpace(home) || !Path.IsPathRooted(home)) return 2;
            bool first;
            using (var single = new Mutex(true, test ? null : @"Local\Trio.Seminar.Desktop", out first)) {
                if (!first) { MessageBox.Show("Trio 已在运行，请切换到现有窗口。", "Trio"); return 0; }
                try {
                    CoreWebView2Environment.SetLoaderDllFolderPath(AppDomain.CurrentDomain.BaseDirectory);
                    Application.EnableVisualStyles();
                    Application.SetCompatibleTextRenderingDefault(false);
                    using (var main = new Window(home, test)) {
                        Application.Run(main);
                        return test && !main.Passed ? 1 : 0;
                    }
                } finally {
                    if (test) {
                        for (int i = 0; i < 20 && Directory.Exists(home); i++) {
                            try { Directory.Delete(home, true); }
                            catch (IOException) { Thread.Sleep(150); }
                            catch (UnauthorizedAccessException) { Thread.Sleep(150); }
                        }
                    }
                }
            }
        }
    }
}
