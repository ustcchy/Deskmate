using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using Record = System.Collections.Generic.Dictionary<string, object>;

namespace Trio {
    // UTF-8 JSON lines over inherited pipes. The login environment and all
    // service credentials remain outside the renderer and command line.
    sealed class Backend : IDisposable {
        readonly SemaphoreSlim gate = new SemaphoreSlim(1, 1);
        readonly Process child;
        bool closed;

        internal static JavaScriptSerializer Json() {
            return new JavaScriptSerializer { MaxJsonLength = 16000000, RecursionLimit = 48 };
        }

        internal static string Text(Record row, string key) {
            object value;
            return row.TryGetValue(key, out value) ? value as string : null;
        }

        internal Backend(string folder, string local, bool smoke) {
            var info = new ProcessStartInfo {
                FileName = Path.Combine(folder, "python", "python.exe"),
                WorkingDirectory = folder,
                Arguments = @"-IBS -X utf8 app\desk.py desktop" + (smoke ? " --offline-stats" : ""),
                RedirectStandardInput = true,
                RedirectStandardOutput = true,
                StandardOutputEncoding = new UTF8Encoding(false, true),
                UseShellExecute = false,
                CreateNoWindow = true
            };
            info.EnvironmentVariables["LOCALAPPDATA"] = local;
            if (smoke) {
                info.EnvironmentVariables["USERPROFILE"] = local;
                info.EnvironmentVariables["APPDATA"] = local;
            }
            child = Process.Start(info);
        }

        internal async Task<string> Ask(object request) {
            var bytes = Encoding.UTF8.GetBytes(Json().Serialize(request) + "\n");
            if (bytes.Length > 524288)
                return Json().Serialize(new { error = "请求过长，请缩短内容。" });
            await gate.WaitAsync();
            try {
                if (closed || child.HasExited) throw new IOException();
                var input = child.StandardInput.BaseStream;
                await input.WriteAsync(bytes, 0, bytes.Length);
                await input.FlushAsync();
                var response = await child.StandardOutput.ReadLineAsync();
                if (String.IsNullOrEmpty(response)) throw new IOException();
                return response;
            } finally {
                gate.Release();
            }
        }

        public void Dispose() {
            if (closed) return;
            closed = true;
            try {
                child.StandardInput.BaseStream.Close();
                if (!child.WaitForExit(5500)) child.Kill();
            } catch (InvalidOperationException) {
            } catch (IOException) {
            } finally {
                child.Dispose();
            }
        }
    }
}
