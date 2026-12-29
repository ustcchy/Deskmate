"""Build a deterministic Windows x64 ZIP with an isolated CPython and a native WebView2 host."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import struct
import subprocess
import tempfile
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT/'src'
WIN = ROOT/'windows'
INFO = plistlib.loads((SRC/'Info.plist').read_bytes())
VERSION = INFO['DeskProductVersion']
BUILD = INFO['CFBundleVersion']
if (VERSION != INFO['CFBundleShortVersionString'] or not re.fullmatch(r'\d+\.\d+(?:\.\d+)?', VERSION)
        or not re.fullmatch(r'\d+', BUILD)):
    raise ValueError('请检查产品版本与构建号。')
NAME = 'Trio-Windows-x64.zip'
PREFIX = 'Trio ' + VERSION + '/'
CACHE = Path(os.environ.get('TRIO_WINDOWS_CACHE', ROOT/'.runtime/windows')).resolve()
OUTPUT = Path(os.environ.get('TRIO_WINDOWS_RELEASE_DIR',ROOT/'dist'/VERSION)).absolute()
PACKAGES = {
    'python': ('https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip',
               '52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964'),
    'compiler': ('microsoft.net.compilers.toolset/4.12.0',
                 'fe24ef31a6ffcb7c49383d2fd362763dee291ad9b9d98cc0c19ef80203b99ebc'),
    'refs': ('microsoft.netframework.referenceassemblies.net48/1.0.3',
             '8a7e348538e7eb91351696911689f49e3d4f63f8bab517432bbe159b8b1104a2'),
    'webview': ('microsoft.web.webview2/1.0.3967.48',
                'c66357ac7f324ec9bcafe5241706a023b4122d8c22300c31de4b0eb220db689e'),
}
REFS = ('mscorlib', 'System', 'System.Core', 'System.Drawing', 'System.Windows.Forms',
        'System.Web.Extensions', 'System.Xml', 'System.Security')
WEBVIEW = ('Microsoft.Web.WebView2.Core.dll', 'Microsoft.Web.WebView2.WinForms.dll')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def package(key):
    url, expected = PACKAGES[key]
    if not url.startswith('https://'):
        url = 'https://api.nuget.org/v3-flatcontainer/' + url + '/' + url.replace('/', '.') + '.nupkg'
    path = CACHE/url.rsplit('/', 1)[1]
    if not path.exists():
        CACHE.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=CACHE) as tmp:
            staged = Path(tmp)/'download'
            with urllib.request.urlopen(url, timeout=120) as response:
                staged.write_bytes(response.read(42000000))
            if digest(staged) != expected:
                raise ValueError('下载文件未通过校验 ' + key)
            os.link(staged, path)
    if path.is_symlink() or digest(path) != expected:
        raise ValueError('依赖校验失败 ' + key)
    return zipfile.ZipFile(path)


def resources():
    # Only the Mac bundle's audited shared resources plus explicit Windows additions.
    allowed = {'Info.plist', 'windows_api.py', 'windows_runtime.py'}
    for item in (SRC/'bundle.txt').read_text(encoding='utf-8').splitlines():
        if item in ('build.zsh', 'bundle.txt', 'setup_local.py', 'bridge.py'):
            continue
        if not re.fullmatch(r'(?:[a-z_]+\.py|web/(?:vendor/)?[a-zA-Z0-9][\w.-]*\.(?:css|js|html|txt|svg))', item):
            raise ValueError('非法资源路径 ' + item)
        allowed.add(item)
    for item in sorted(allowed):
        src = SRC/item
        if src.resolve() != src or not src.is_file():
            raise ValueError('缺少资源或存在链接 ' + item)
        yield 'app/'+item, src.read_bytes()


def dependencies():
    with package('python') as src:
        for name in src.namelist():
            if '/' in name or '\\' in name or ':' in name:
                raise ValueError(name)
            yield 'python/'+name, src.read(name)
    with package('webview') as src:
        for name in WEBVIEW:
            yield name, src.read('lib/net462/'+name)
        yield 'WebView2Loader.dll', src.read('runtimes/win-x64/native/WebView2Loader.dll')
        for name in ('LICENSE.txt', 'NOTICE.txt'):
            yield 'WebView2-'+name, src.read(name)
    yield 'Trio.exe.config', (WIN/'Trio.exe.config').read_bytes()
    yield '使用说明.txt', b'\xef\xbb\xbf' + (ROOT/'docs/Windows.md').read_text(encoding='utf-8').replace('\n','\r\n').encode()


def compile_host(tmp, files):
    dotnet = os.environ.get('TRIO_DOTNET') or shutil.which('dotnet')
    if not dotnet:
        raise RuntimeError('构建机需要 .NET 8 运行时，请设置 TRIO_DOTNET 或 PATH。')
    with package('compiler') as src:
        for name in ('csc.dll', 'csc.deps.json', 'csc.runtimeconfig.json',
                     'Microsoft.CodeAnalysis.dll', 'Microsoft.CodeAnalysis.CSharp.dll'):
            (tmp/name).write_bytes(src.read('tasks/netcore/bincore/'+name))
    with package('refs') as src:
        for ref in REFS:
            (tmp/(ref+'.dll')).write_bytes(src.read('build/.NETFramework/v4.8/'+ref+'.dll'))
    for name in WEBVIEW:
        (tmp/name).write_bytes(files[name])
    parts = (VERSION.split('.') + ['0'])[:3] + [BUILD]
    assembly = '.'.join(parts)
    (tmp/'Version.cs').write_text(f'''using System.Reflection;
[assembly: AssemblyTitle("Trio")]
[assembly: AssemblyProduct("Trio")]
[assembly: AssemblyDescription("Trio · 研讨")]
[assembly: AssemblyVersion("{assembly}")]
[assembly: AssemblyFileVersion("{assembly}")]
[assembly: AssemblyInformationalVersion("{VERSION}")]
namespace Trio {{ static class Build {{ public const string Version = "{VERSION}"; }} }}
''', encoding='utf-8')
    args = [dotnet, 'csc.dll', '-nologo', '-noconfig', '-nostdlib+', '-deterministic+', '-optimize+',
            '-warnaserror+', '-target:winexe', '-platform:x64', '-out:Trio.exe', '-codepage:65001',
            '-win32icon:'+str(WIN/'Trio.ico'), '-win32manifest:'+str(WIN/'Trio.manifest')]
    args.extend('-r:'+name+'.dll' for name in REFS)
    args.extend('-r:'+name for name in WEBVIEW)
    args.extend(['Version.cs', *(str(WIN/name) for name in ('Trio.cs','Backend.cs','Dialogs.cs'))])
    subprocess.run(args, cwd=tmp, check=True, timeout=100,
                   env=dict(os.environ, DOTNET_CLI_TELEMETRY_OPTOUT='1', DOTNET_CLI_HOME=str(tmp)))
    return (tmp/'Trio.exe').read_bytes()


def check_pe(data, gui=False):
    start = struct.unpack_from('<I', data, 60)[0]
    if (data[:2] != b'MZ' or data[start:start+6] != b'PE\0\0\x64\x86' or
            struct.unpack_from('<H', data, start+24)[0] != 0x20b or
            (gui and struct.unpack_from('<H', data, start+24+68)[0] != 2)):
        raise ValueError('需要 x64 Windows PE 文件。')


def verify(path, files):
    with zipfile.ZipFile(path) as z:
        if sorted(z.namelist()) != sorted(PREFIX+name for name in files):
            raise ValueError('Windows 包文件清单不一致。')
        for name, data in files.items():
            if any(str(p).encode() in data or str(p).encode('utf-16le') in data for p in (ROOT, Path.home())):
                raise ValueError('文件包含构建机个人路径 ' + name)
            if z.read(PREFIX+name) != data:
                raise ValueError('压缩包内容不一致 ' + name)
        for name in ('Trio.exe','python/python.exe','WebView2Loader.dll'):
            check_pe(files[name], name == 'Trio.exe')
        for name in ('python/_sqlite3.pyd','python/_ctypes.pyd','python/_ssl.pyd','app/web/index.html',
                     'python/python314._pth','python/python314.zip','python/LICENSE.txt'):
            if not files[name]:
                raise ValueError(name)
        if os.name == 'nt':
            with tempfile.TemporaryDirectory() as folder:
                z.extractall(folder)
                exe = Path(folder)/PREFIX/'Trio.exe'
                subprocess.run([exe, '--self-test'], check=True, cwd=exe.parent, timeout=110)


def inputs():
    parts = dict(resources())
    for name in ('Trio.cs', 'Dialogs.cs', 'Backend.cs', 'Trio.ico', 'Trio.manifest', 'Trio.exe.config'):
        parts['windows/'+name] = (WIN/name).read_bytes()
    for name in ('tools/windows.py', 'src/bundle.txt', 'docs/Windows.md'):
        parts[name] = (ROOT/name).read_bytes()
    value = hashlib.sha256()
    for name, data in sorted(parts.items()):
        value.update(name.encode() + b'\0' + hashlib.sha256(data).digest())
    return value.hexdigest()


def release(folder, version):
    # Offline release preflight. Never upload additional paths from a receipt.
    record = folder/'windows-release.json'
    archive = folder/NAME
    if record.is_symlink() or archive.is_symlink() or not archive.is_file():
        raise ValueError('Windows 构建记录或压缩包缺失或含链接。')
    data = json.loads(record.read_bytes())
    if (version != VERSION or data.get('version') != version or data.get('inputs') != inputs()
            or archive.stat().st_size != data.get('size') or digest(archive) != data.get('sha256')):
        raise ValueError('Windows 版本、源码或包已变化，请重新构建。')
    return archive, data['sha256']


def build(output):
    if output.exists() or output.is_symlink():
        raise FileExistsError('请使用空闲输出路径，已有构建不会被覆盖。')
    before = inputs()
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        root = Path(tmp)
        dist = root/'dist'
        dist.mkdir()
        files = dict(resources())
        files.update(dependencies())
        files['Trio.exe'] = compile_host(root, files)
        path = dist/NAME
        with zipfile.ZipFile(path, 'x') as archive:
            for name, data in sorted(files.items()):
                entry = zipfile.ZipInfo(PREFIX+name)
                entry.create_system = 0
                entry.external_attr = 0x20
                archive.writestr(entry, data, zipfile.ZIP_DEFLATED, compresslevel=8)
        verify(path, files)
        checksum = digest(path)
        (dist/(NAME+'.sha256')).write_text(checksum+'  '+NAME+'\n', encoding='ascii')
        receipt = dict(version=VERSION, inputs=before, size=path.stat().st_size, sha256=checksum)
        (dist/'windows-release.json').write_text(json.dumps(receipt, indent=2)+'\n', encoding='utf-8')
        release(dist, VERSION)
        if output.exists():
            raise FileExistsError(output)
        dist.rename(output)
    print(f'Trio {VERSION} · Windows x64 · {len(files)} files\n{output/NAME}\nSHA-256 {checksum}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, default=OUTPUT)
    build(parser.parse_args().output.absolute())
