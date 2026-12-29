"""Windows-only storage, CLI discovery and process handling. No shell launchers."""
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
from urllib.parse import urlsplit

NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
NAMES = {'codex': ('codex.exe',), 'gemini': ('agy.exe', 'antigravity.exe')}


def data_dir():
    root = Path(os.environ.get('LOCALAPPDATA', ''))
    if not root.is_absolute():
        raise OSError('缺少 Windows 本地应用数据目录。')
    return root / 'Trio'


def linked(info):
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, 'st_file_attributes', 0) & 0x400)


def check_path(path):
    # Windows junctions, mount points and other reparse points also redirect access.
    for item in (*reversed(path.parents), path):
        try:
            info = item.lstat()
        except FileNotFoundError:
            break
        if linked(info):
            raise OSError('不能通过链接或目录联接访问本机数据。')


def regular(path):
    check_path(path)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise OSError('文件类型不受支持。')
    return info


def read_document(root, parts):
    # The model supplies relative POSIX memory names. Reject Windows absolute
    # paths, alternate data streams, device names, aliases and special files.
    if not parts or any(not p or '/' in p or '\\' in p or ':' in p or p in ('.', '..')
                        or p.endswith((' ', '.')) or getattr(os.path,'isreserved',lambda _:False)(p)
                        for p in parts):
        raise OSError('文件名无效。')
    path = root.joinpath(*parts)
    before = regular(path)
    file = path.open('rb')
    try:
        after = os.fstat(file.fileno())
        if not os.path.samestat(before, after) or after.st_nlink != 1:
            raise OSError('文件已变化。')
        check_path(path)
        return file
    except BaseException:
        file.close()
        raise


def walk(root):
    check_path(root)
    for folder, dirs, names in os.walk(root, followlinks=False):
        base = Path(folder)
        check_path(base)
        dirs[:] = [d for d in dirs if not linked((base/d).lstat())]
        yield base, dirs, names


def write_private(path, data):
    from store import private_dir
    private_dir(path.parent)
    check_path(path)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        new = Path(tmp) / 'new'
        new.write_bytes(data)
        new.replace(path)


def loopback_proxies(proxies):
    result = {}
    for kind in ('http', 'https'):
        try:
            uri = urlsplit(proxies.get(kind, ''))
            if (uri.scheme == 'http' and uri.hostname in ('localhost', '127.0.0.1', '::1')
                    and uri.port and uri.username is None and not uri.query and not uri.fragment
                    and uri.path in ('', '/')):
                host = '[::1]' if uri.hostname == '::1' else uri.hostname
                result[kind.upper() + '_PROXY'] = f'http://{host}:{uri.port}'
        except ValueError:
            pass
    return result


def environment():
    # No inherited cloud keys, CODEX_HOME or arbitrary client configuration.
    keys = ('SYSTEMROOT', 'WINDIR', 'COMSPEC', 'PATHEXT', 'TEMP', 'TMP', 'USERPROFILE',
            'LOCALAPPDATA', 'APPDATA', 'PROGRAMDATA', 'HOMEDRIVE', 'HOMEPATH', 'USERNAME',
            'PROGRAMFILES', 'PROGRAMFILES(X86)', 'PROGRAMW6432', 'PROCESSOR_ARCHITECTURE',
            'NUMBER_OF_PROCESSORS', 'USERDOMAIN', 'PUBLIC', 'ALLUSERSPROFILE')
    env = {k: os.environ[k] for k in keys if os.environ.get(k)}
    system = Path(env['SYSTEMROOT'])
    env['PATH'] = os.pathsep.join(map(str, (system/'System32', system, system/'System32/Wbem',
                                           system/'System32/WindowsPowerShell/v1.0')))
    env.update(HOME=str(Path.home()), NO_COLOR='1', LANG='en_US.UTF-8')
    return env


def candidates(role):
    home = Path.home()
    for folder in (home/'.local/bin', home/'.codex/bin', home/'.antigravity/bin',
                   home/'.gemini/antigravity/bin', home/'.antigravity/antigravity/bin',
                   data_dir().parent/'Programs/Codex/resources',
                   data_dir().parent/'Programs/Antigravity/bin'):
        for leaf in NAMES[role]:
            yield folder/leaf
    if role == 'codex' and os.environ.get('APPDATA'):
        base = Path(os.environ['APPDATA'])/'npm/node_modules/@openai/codex'
        for parent in (base/'node_modules/@openai/codex-win32-x64', base, base.parent/'codex-win32-x64'):
            for layout in ('bin', 'codex'):
                yield parent/'vendor/x86_64-pc-windows-msvc'/layout/'codex.exe'
    for folder in os.environ.get('PATH', '').split(os.pathsep):
        base = Path(folder.strip('"'))
        if base.is_absolute() and not str(base).startswith('\\\\'):
            for leaf in NAMES[role]:
                yield base/leaf


def picker_hint(role):
    # An unsigned npm binary may be suggested to the native picker, never auto-run.
    for path in candidates(role):
        if path.is_absolute() and not str(path).startswith('\\\\') and path.is_file() and not path.is_symlink():
            return str(path)
    return ''


def signature(path, role):
    # Use the OS trust store. A selected path never becomes PowerShell source.
    env = environment()
    env['TRIO_CLI_FILE'] = str(path)
    ps = Path(env['SYSTEMROOT'])/'System32/WindowsPowerShell/v1.0/powershell.exe'
    script = ("$s=Get-AuthenticodeSignature -LiteralPath $env:TRIO_CLI_FILE; "
              "if ($s.Status -ne 'Valid') {exit 1}; "
              "$s.SignerCertificate.GetNameInfo([System.Security.Cryptography.X509Certificates.X509NameType]::SimpleName,$false)")
    try:
        proc = subprocess.run([str(ps), '-NoLogo', '-NonInteractive', '-NoProfile', '-Command', script],
                              cwd=ps.parent, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=15, creationflags=NO_WINDOW)
        names = ('Google LLC', 'Google Inc') if role == 'gemini' else (
            'OpenAI', 'OpenAI, L.L.C.', 'OpenAI, LLC', 'OpenAI, Inc.', 'OpenAI OpCo, LLC')
        return proc.returncode == 0 and proc.stdout.decode('ascii', 'replace').strip() in names
    except (OSError, subprocess.SubprocessError):
        return False


@lru_cache(maxsize=20)
def _trusted(path, role, digest, identity):
    if role == 'codex' and digest:
        with path.open('rb') as file:
            check = hashlib.sha256()
            for chunk in iter(lambda: file.read(1024*1024), b''):
                check.update(chunk)
            return check.hexdigest() == digest
    return signature(path, role)


def approved(path, role, digest=''):
    if (not path.is_absolute() or str(path).startswith('\\\\') or path.name.lower() not in NAMES[role]
            or not path.drive or ':' in path.name):
        return False
    try:
        info = path.lstat()
        if linked(info) or not stat.S_ISREG(info.st_mode):
            return False
        identity = (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size)
        return _trusted(path, role, digest, identity)
    except (OSError, ValueError):
        return False


def select(role, name, digest=''):
    """Only the native file picker can set a path. Unsigned Codex requires an explicit hash confirmation."""
    from store import DeskError
    if role not in NAMES or not isinstance(name, str) or not isinstance(digest, str):
        raise DeskError('请选择本机客户端。')
    if digest and (role != 'codex' or not re.fullmatch('[a-f0-9]{64}', digest)):
        raise DeskError('客户端校验值无效。')
    path = Path(name)
    if not approved(path, role, digest):
        raise DeskError('请选择 Google 签名的 agy.exe 或 antigravity.exe。' if role == 'gemini'
                        else '请选择可信的 codex.exe，文件变更后需重新确认。')
    write_private(data_dir()/(role+'-cli.json'), json.dumps(dict(path=str(path), digest=digest)).encode())


def executable(role):
    saved = data_dir()/(role+'-cli.json')
    try:
        if regular(saved).st_size <= 16384:
            config = json.loads(saved.read_bytes())
            path = Path(config['path'])
            digest = config.get('digest', '')
            if isinstance(digest, str) and approved(path, role, digest):
                return path
    except (OSError, KeyError, TypeError, ValueError):
        pass
    for path in dict.fromkeys(candidates(role)):
        if approved(path, role):
            return path
    raise FileNotFoundError('请在「设置 → 模型与连接」中选择 ' +
                            ('codex.exe。' if role == 'codex' else 'agy.exe。'))


def attach_job(proc):
    """Own each CLI tree until it exits, including descendants holding inherited pipes."""
    import ctypes as c
    from ctypes import wintypes as wt
    kernel = c.WinDLL('kernel32', use_last_error=True)
    kernel.CreateJobObjectW.restype = wt.HANDLE
    handle = kernel.CreateJobObjectW(None, None)
    if not handle:
        raise c.WinError(c.get_last_error())
    job = wt.HANDLE(handle)
    try:
        class Limits(c.Structure):
            _fields_ = [('perProcess', c.c_int64), ('perJob', c.c_int64), ('flags', wt.DWORD),
                        ('minWS', c.c_size_t), ('maxWS', c.c_size_t), ('active', wt.DWORD),
                        ('affinity', c.c_size_t), ('priority', wt.DWORD), ('schedule', wt.DWORD)]
        class Extended(c.Structure):
            _fields_ = [('basic', Limits), ('io', c.c_uint64 * 6), ('memory', c.c_size_t * 4)]
        limits = Extended()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel.SetInformationJobObject(job, 9, c.byref(limits), c.sizeof(limits)):
            raise c.WinError(c.get_last_error())
        if not kernel.AssignProcessToJobObject(job, wt.HANDLE(int(proc._handle))):
            raise c.WinError(c.get_last_error())
        proc.trio_job = job
    except BaseException:
        kernel.CloseHandle(job)
        raise


def terminate(proc):
    job = getattr(proc, 'trio_job', None)
    if job:
        import ctypes
        ctypes.windll.kernel32.CloseHandle(job)
        proc.trio_job = None
    if proc.poll() is None:
        proc.kill()
    proc.wait(timeout=5)
