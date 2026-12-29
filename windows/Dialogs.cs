using System;
using System.Drawing;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Threading.Tasks;
using System.Windows.Forms;
using Record = System.Collections.Generic.Dictionary<string, object>;

namespace Trio {
    static class Dialogs {
        internal static async Task<string> Select(Form owner, Backend backend, bool codex) {
            var provider = codex ? "codex" : "gemini";
            var hint = await backend.Ask(new { action = "windows-picker", provider });
            var suggested = Backend.Text(Backend.Json().Deserialize<Record>(hint), "path");
            using (var picker = new OpenFileDialog {
                Title = codex ? "选择 Codex CLI" : "选择 Google 签名的 Antigravity CLI",
                Filter = codex ? "Codex CLI|codex.exe" : "Antigravity CLI|agy.exe;antigravity.exe",
                CheckFileExists = true, RestoreDirectory = true
            }) {
                if (!String.IsNullOrEmpty(suggested)) {
                    picker.InitialDirectory = Path.GetDirectoryName(suggested);
                    picker.FileName = Path.GetFileName(suggested);
                }
                if (picker.ShowDialog(owner) != DialogResult.OK) return "{\"cancelled\":true}";
                string path = picker.FileName, digest = "";
                if (codex) {
                    // CLI distributions can be unsigned. Pin only the exact bytes
                    // selected through this dialog. A replacement needs fresh consent.
                    if (!String.Equals(Path.GetFileName(path), "codex.exe", StringComparison.OrdinalIgnoreCase)
                            || path.StartsWith(@"\\", StringComparison.Ordinal))
                        return Backend.Json().Serialize(new { error = "请选择本机 codex.exe。" });
                    using (var hash = SHA256.Create())
                    using (var file = File.OpenRead(path))
                        digest = BitConverter.ToString(hash.ComputeHash(file)).Replace("-", "").ToLowerInvariant();
                    if (MessageBox.Show(owner, "确认信任这个 Codex CLI 吗？\n\n" + path +
                            "\n\nSHA-256\n" + digest + "\n\n请先核实来源。选中的程序将以你的账户运行，并接收研讨内容。文件更换后需重新确认。",
                            "连接 Codex", MessageBoxButtons.OKCancel, MessageBoxIcon.Warning,
                            MessageBoxDefaultButton.Button2) != DialogResult.OK) return "{\"cancelled\":true}";
                }
                return await backend.Ask(new { action = "windows-select",
                    provider, path, digest });
            }
        }

        internal static string Export(Form owner, string text, bool markdown) {
            if (text == null) throw new ArgumentException();
            string ext = markdown ? "md" : "txt";
            using (var picker = new SaveFileDialog {
                Title = "导出明文文件", RestoreDirectory = true, DefaultExt = ext,
                FileName = "Trio-" + (markdown ? "研讨-" : "讨论-") + DateTime.Now.ToString("yyyyMMdd-HHmm") + "." + ext,
                Filter = markdown ? "Markdown 文件|*.md" : "文本文件|*.txt",
                AddExtension = true, OverwritePrompt = true
            }) {
                if (picker.ShowDialog(owner) != DialogResult.OK) return "{\"saved\":false}";
                if (!String.Equals(Path.GetExtension(picker.FileName), "." + ext, StringComparison.OrdinalIgnoreCase))
                    return Backend.Json().Serialize(new { error = "请选择匹配的导出文件类型。" });
                string temp = Path.Combine(Path.GetDirectoryName(picker.FileName), Path.GetRandomFileName());
                var output = new FileStream(temp, FileMode.CreateNew, FileAccess.Write);
                try {
                    using (output)
                    using (var writer = new StreamWriter(output, new UTF8Encoding(false))) writer.Write(text);
                    if (File.Exists(picker.FileName)) File.Replace(temp, picker.FileName, null);
                    else File.Move(temp, picker.FileName);
                } finally {
                    if (File.Exists(temp)) File.Delete(temp);
                }
                return "{\"saved\":true}";
            }
        }

        internal static async Task<string> Key(Form owner, Backend backend, Record data, bool edit) {
            string provider = Backend.Text(data, "provider"), address = Backend.Text(data, "base");
            var json = Backend.Json();
            var reply = await backend.Ask(new { action = "windows-key", provider, @base = address, op = "status" });
            var info = json.Deserialize<Record>(reply);
            string state = Backend.Text(info, "status"), target = Backend.Text(info, "base");
            if (state == null || !edit || state == "failed" || target == null) return reply;
            bool saved = state == "saved";
            using (var form = new Form {
                Text = (provider == "deepseek" ? "DeepSeek" : "自定义") + " API Key",
                FormBorderStyle = FormBorderStyle.FixedDialog, StartPosition = FormStartPosition.CenterParent,
                ShowInTaskbar = false, MinimizeBox = false, MaximizeBox = false, Font = owner.Font,
                ClientSize = new Size(482, 228)
            }) {
                var description = new Label {
                    Text = "密钥由当前 Windows 账户加密保存，仅用于以下地址。", AutoSize = true, Location = new Point(20, 18)
                };
                var url = new TextBox { Text = target, ReadOnly = true, Multiline = true,
                    ScrollBars = ScrollBars.Vertical, Bounds = new Rectangle(20, 48, 442, 56), TabStop = false };
                var key = new TextBox { UseSystemPasswordChar = true, AccessibleName = "API Key",
                    Bounds = new Rectangle(20, 120, 354, 28), TabIndex = 0 };
                var paste = new Button { Text = "粘贴", Bounds = new Rectangle(384, 117, 78, 30) };
                paste.Click += (s, e) => { key.SelectAll(); key.Paste(); key.Focus(); };
                var save = new Button { Text = saved ? "更换密钥" : "保存密钥", DialogResult = DialogResult.OK,
                    Bounds = new Rectangle(270, 172, 96, 34), Enabled = false };
                key.TextChanged += (s, e) => save.Enabled = key.Text.Trim().Length > 0;
                var cancel = new Button { Text = "取消", DialogResult = DialogResult.Cancel,
                    Bounds = new Rectangle(376, 172, 86, 34) };
                var remove = new Button { Text = "移除密钥", DialogResult = DialogResult.No, Visible = saved,
                    Bounds = new Rectangle(20, 172, 100, 34) };
                form.SuspendLayout();
                form.AutoScaleDimensions = new SizeF(96, 96);
                form.AutoScaleMode = AutoScaleMode.Dpi;
                form.AcceptButton = save;
                form.CancelButton = cancel;
                form.Controls.AddRange(new Control[] { description, url, key, paste, save, cancel, remove });
                form.ResumeLayout();
                form.Shown += (s, e) => key.Focus();
                var answer = form.ShowDialog(owner);
                string token = answer == DialogResult.OK ? key.Text.Trim() : null;
                key.Clear();
                if (answer == DialogResult.No && saved && MessageBox.Show(owner,
                        "仅移除本机保存的密钥？\n" + target, "移除密钥", MessageBoxButtons.YesNo,
                        MessageBoxIcon.Question, MessageBoxDefaultButton.Button2) == DialogResult.Yes)
                    return await backend.Ask(new { action = "windows-key", provider, @base = address, op = "remove" });
                if (token == null) return "{\"status\":\"cancelled\"}";
                return await backend.Ask(new { action = "windows-key", provider, @base = address, op = "set", key = token });
            }
        }
    }
}
