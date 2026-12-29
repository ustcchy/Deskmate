"""User-initiated updates for Trio. The WebView never chooses a URL, path or command."""
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import plistlib
import re
import secrets
import shutil
import stat
import subprocess
import tempfile
import threading
import zipfile

import releases
from releases import ReleaseError, version_key

REPO = 'ustcchy/Trio'
MIB = 1024 * 1024
NETWORK = '未能连接 GitHub，请检查网络或系统代理后重试。'
APP_ARCHIVES = ('Trio-macOS-arm64.zip','Trio-Local-macOS-arm64.zip')
ASSET_BASE = f'https://github.com/{REPO}/releases/download/v'
INDEX_NAME = 'Trio-update.json'
RELEASE_INDEX = f'https://github.com/{REPO}/releases/latest/download/{INDEX_NAME}'


class GitHubUnavailable(ReleaseError):
    """Transport or HTTP failure, distinct from a failed integrity check."""


def environment():
    from agents import system_proxy
    return dict(PATH='/usr/bin:/bin:/usr/sbin:/sbin', HOME=str(Path.home()), LANG='en_US.UTF-8',
                **system_proxy())


def download(url, limit, seconds=15):
    """Use system TLS, no user curl configuration, cookies or credentials."""
    cmd = ['/usr/bin/curl', '--disable', '--proto', '=https', '--fail', '--silent',
           '--connect-timeout', '8', '--max-time', str(seconds), '--max-filesize', str(limit),
           '--user-agent', 'Trio/' + releases.VERSION, url]
    # Only fixed GitHub release attachments can redirect to the HTTPS CDN.
    if url == RELEASE_INDEX or (url.startswith(ASSET_BASE) and
            re.fullmatch(r'[0-9]+(?:\.[0-9]+){1,2}/Trio(?:-Local)?-macOS-arm64\.zip',url[len(ASSET_BASE):])):
        cmd[2:2] = ['--location', '--proto-redir', '=https', '--max-redirs', '4']
    try:
        with subprocess.Popen(cmd, env=environment(), stdin=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, stdout=subprocess.PIPE) as proc:
            data = proc.stdout.read(limit + 1)
            if len(data) > limit:
                proc.kill()
                raise ReleaseError('GitHub 返回的文件过大，已停止更新。')
            code = proc.wait()
    except OSError as exc:
        raise GitHubUnavailable(NETWORK) from exc
    if code == 22:
        raise GitHubUnavailable('GitHub 暂时无法提供此版本或已限制访问，请稍后重试。')
    if code or not data:
        raise GitHubUnavailable(NETWORK)
    return data


def release_index(expected=None):
    """A second GitHub endpoint for networks sharing the public API quota."""
    try:
        data = json.loads(download(RELEASE_INDEX, MIB, 20))
        version_key(data['version'])
        if (data['repository'] != REPO or not re.fullmatch('[0-9a-f]{40}', data['commit'])
                or data['truncated'] is not False or not isinstance(data['tree'], list) or not data['tree']):
            raise ValueError
        if expected and data['commit'] != expected:
            raise ReleaseError('GitHub 发布版本已变化，请重新检查更新。')
        return data
    except (KeyError, TypeError, ValueError, RecursionError) as exc:
        raise ReleaseError('GitHub 发布清单不完整，已停止更新。') from exc


def latest_tag():
    """Compare all stable numeric tags. The repository need not have GitHub Releases."""
    tags = {}
    for page in range(1, 11):
        try:
            data = download(f'https://api.github.com/repos/{REPO}/tags?per_page=100&page={page}', MIB)
        except GitHubUnavailable:
            release = release_index()
            return release['version'], release['commit']
        try:
            items = json.loads(data)
            # On a repository rename, never follow a URL supplied by the API body.
            if isinstance(items, dict) and items.get('message') == 'Moved Permanently':
                release = release_index()
                return release['version'], release['commit']
            if not isinstance(items, list) or len(items) > 100:
                raise ValueError
            for item in items:
                name = item['name']
                if not isinstance(name, str) or not name.startswith('v'):
                    continue
                label = name[1:]
                try:
                    version_key(label)
                except ReleaseError:
                    continue
                sha = item['commit']['sha']
                if not re.fullmatch('[0-9a-f]{40}', sha) or tags.setdefault(label, sha) != sha:
                    raise ValueError
        except (KeyError, TypeError, ValueError, RecursionError) as exc:
            raise ReleaseError('无法核对 GitHub 的版本信息，请稍后重试。') from exc
        if len(items) < 100:
            break
    else:
        raise ReleaseError('GitHub 版本列表过长，未能确定最新版。')
    if not tags:
        raise ReleaseError('GitHub 上暂时没有可用的正式版本标签。')
    label = max(tags, key=lambda v: (version_key(v), v))
    return label, tags[label]


def release_notes(label, sha):
    try:
        body = download(f'https://raw.githubusercontent.com/{REPO}/{sha}/CHANGELOG.md', MIB, 10).decode()
    except (ReleaseError, UnicodeError):
        return '暂时无法读取版本说明。可稍后再试。'
    for section in re.split(r'(?m)^##[ \t]+', body)[1:]:
        if re.match(re.escape(label) + r'(?:\s|$)', section):
            return section[len(label):].strip(' ·\r\n')[:2400]
    return '此版本没有单独的更新说明。'


def check(offline=False):
    local = releases.latest(releases.DIST, releases.VERSION, missing_ok=True)
    notice = ''
    if not offline:
        try:
            label, sha = latest_tag()
        except ReleaseError as exc:
            if not local:
                raise
            notice = str(exc)
        else:
            floor = version_key(local or releases.VERSION)
            if version_key(label) > floor:
                return dict(state='offer', version=label, sha=sha, notes=release_notes(label, sha))
    if local:
        return dict(state='offer', version=local, sha='', notes=notice or '新版已在本机完成构建和签名校验。')
    return dict(state='current', version=releases.VERSION, offline=offline)


def verify_sources(root, sha):
    """Check every build input against the Git blob ID for this commit, independent of ZIP metadata."""
    try:
        try:
            response = download(f'https://api.github.com/repos/{REPO}/git/trees/{sha}?recursive=1', 3 * MIB)
            tree = json.loads(response)
        except GitHubUnavailable:
            tree = release_index(sha)
        if tree['truncated'] is not False:
            raise ValueError
        expected = {}
        for entry in tree['tree']:
            name = entry['path']
            if entry['type'] == 'tree' or not (name.startswith('src/') or name == 'tools/mac.json'):
                continue
            if entry['type'] != 'blob' or entry['mode'] not in ('100644', '100755') or name in expected:
                raise ValueError
            expected[name] = entry['sha']
        actual = {}
        for path in root.rglob('*'):
            if path.is_file():
                contents = path.read_bytes()
                blob = b'blob %d\0' % len(contents) + contents
                actual[path.relative_to(root).as_posix()] = hashlib.sha1(blob).hexdigest()
        if not expected or actual != expected:
            raise ValueError
    except (KeyError, TypeError, ValueError, AttributeError, RecursionError) as exc:
        raise ReleaseError('源码文件与 GitHub 提交记录不一致，已停止安装。') from exc


def unpack(data, root, label, sha):
    """Select only ordinary build inputs from the exact commit, never extract arbitrary paths."""
    prefix = 'Trio-' + sha + '/'
    size = 0
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if archive.comment != sha.encode('ascii') or len(archive.filelist) > 4096:
            raise ReleaseError('源码包的提交号或文件数量异常。')
        for item in archive.infolist():
            name = item.filename
            kind = stat.S_IFMT(item.external_attr >> 16)
            if (not name.startswith(prefix) or '\\' in name or '\0' in item.orig_filename
                    or '..' in name.split('/') or kind not in (0, stat.S_IFREG, stat.S_IFDIR)):
                raise ReleaseError('源码包包含不安全的路径或链接。')
            part = name[len(prefix):]
            if item.is_dir() or not (part.startswith('src/') or part == 'tools/mac.json'):
                continue
            size += item.file_size
            if (size > 32 * MIB or item.file_size > 8 * MIB or not re.fullmatch(
                    r'(?:src/(?:web/(?:vendor/)?)?[a-zA-Z0-9][a-zA-Z0-9._-]*|tools/mac\.json)', part)):
                raise ReleaseError('源码包的文件格式或大小不符合要求。')
            dest = root / part
            dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with dest.open('xb') as out:
                out.write(archive.read(item))
    src = root / 'src'
    info = plistlib.loads((src / 'Info.plist').read_bytes())
    if (info.get('CFBundleShortVersionString') != label or info.get('DeskProductVersion') != label
            or info.get('CFBundleIdentifier') != 'local.tongzhuo.Desk'
            or info.get('CFBundleExecutable') != 'Tongzhuo' or info.get('CFBundlePackageType') != 'APPL'):
        raise ReleaseError('下载的源码与 Trio 版本标签不符，已停止安装。')
    minimum = info.get('LSMinimumSystemVersion')
    if version_key(minimum) > version_key(platform.mac_ver()[0]):
        raise ReleaseError(f'此版本需要 macOS {minimum} 或更高版本。')
    files = (src / 'bundle.txt').read_text().splitlines()
    required = {'desk.py', 'desktop.py', 'releases.py', 'updater.py', 'build.zsh', 'bundle.txt',
                'official.py', 'web/index.html', 'web/app.js', 'web/seminar.js', 'store.py'}
    if not required.issubset(files) or len(files) != len(set(files)):
        raise ReleaseError('新版缺少必要的应用资源。')
    for name in files:
        if not re.fullmatch(r'(?:web/(?:vendor/)?)?[a-zA-Z0-9][a-zA-Z0-9._-]*', name) or not (src / name).is_file():
            raise ReleaseError('新版的应用资源清单有误。')
        if name.endswith('.py'):
            compile((src / name).read_bytes(), name, 'exec')
    return src


def check_space(folder, source=False):
    minimum = 1536 if source else 192
    if shutil.disk_usage(folder).free < minimum * MIB:
        raise ReleaseError(f'磁盘空间不足。请留出至少 {minimum} MiB 可用空间后重试。')


def fetch_app(label, sha, progress):
    version_key(label)
    if not isinstance(sha,str) or not re.fullmatch('[0-9a-f]{40}',sha):
        raise ReleaseError('GitHub 提交号有误。')
    name = APP_ARCHIVES[int(releases.PREVIEW)]
    url = f'https://raw.githubusercontent.com/{REPO}/{sha}/tools/macos-release.json'
    try:
        manifest = json.loads(download(url, 16384))
        spec = manifest['assets'][name]
        size, digest = spec['size'], spec['sha256']
        if (manifest['version'] != label or type(size) is not int or not 0 < size <= 32 * MIB
                or not re.fullmatch('[0-9a-f]{64}', digest)):
            raise ValueError
    except (KeyError, ValueError, TypeError, RecursionError) as exc:
        raise ReleaseError('Mac 应用校验清单有误，请稍后重新检查更新。') from exc
    progress('正在从 GitHub 下载已编译的 Mac 应用…')
    data = download(ASSET_BASE + label + '/' + name, size, 150)
    if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
        raise ReleaseError('下载包与 GitHub 发布提交中的校验值不符，已保留原版本。')
    return data


def unpack_app(data, work, label):
    """Extract our file-only archive into an empty directory without trusting ZIP modes."""
    app = releases.bundle(work, label)
    app.mkdir(mode=0o700)
    prefix = 'Trio.app/Contents/'
    total = 0
    with zipfile.ZipFile(io.BytesIO(data)) as package:
        if not 0 < len(package.filelist) <= 2048:
            raise ReleaseError('应用文件数量异常。')
        for item in package.infolist():
            name = item.filename
            part = name[len(prefix):]
            total += item.file_size
            if (total > 100*MIB or not name.startswith(prefix) or '\0' in item.orig_filename
                    or not re.fullmatch(r'[a-zA-Z0-9_][a-zA-Z0-9_.+-]*(/[a-zA-Z0-9_][a-zA-Z0-9_.+-]*)*',part)
                    or stat.S_IFMT(item.external_attr >> 16) != stat.S_IFREG):
                raise ReleaseError('应用包含意外路径、链接或超大文件。')
            path = app / 'Contents' / part
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with path.open('xb') as fp:
                fp.write(package.read(item))
            path.chmod(0o755 if (item.external_attr >> 16) & 0o111 else 0o644)
    info = plistlib.loads((app / 'Contents/Info.plist').read_bytes())
    if (info.get('DeskProductVersion') != label or info.get('CFBundleIdentifier') != releases.IDENTIFIER
            or not os.access(app / 'Contents/Resources/python/bin/python3.12', os.X_OK)):
        raise ReleaseError('下载包版本或应用标识不符，或缺少运行环境。')
    minimum = info.get('LSMinimumSystemVersion')
    if version_key(minimum) > version_key(platform.mac_ver()[0]):
        raise ReleaseError(f'此版本需要 macOS {minimum} 或更高版本。')
    return app


def install(label, sha, progress):
    if not releases.CURRENT or version_key(label) <= version_key(releases.VERSION):
        raise ReleaseError('只允许在 Trio 应用内安装更新版本。')
    target = releases.build_target(label)
    if os.path.lexists(target) or os.path.lexists(releases.DIST / '.releases' / label):
        raise ReleaseError('本机已有同名应用或构建记录，未覆盖。请重新检查更新。')
    check_space(releases.DIST)
    progress('正在复核 GitHub 版本…')
    if latest_tag() != (label, sha):
        raise ReleaseError('GitHub 版本在确认后发生变化，请重新检查更新。')
    with tempfile.TemporaryDirectory(dir=releases.DIST, prefix='.update-') as tmp:
        work = Path(tmp)
        progress('正在核对应用版本和下载清单…')
        data = fetch_app(label, sha, progress)
        progress('正在校验并安装应用…')
        try:
            unpack_app(data, work, label)
            return releases.publish(work, label)
        except ReleaseError:
            raise
        except Exception as exc:
            raise ReleaseError('应用包损坏或签名验证失败，已保留当前版本。') from exc


def first_install(progress):
    """Optional developer build from a local source checkout. Never used by in-app updates."""
    releases.build_target()
    latest = releases.latest(releases.DIST, missing_ok=True)
    if latest and version_key(latest) >= version_key(releases.VERSION):
        progress('本机已有相同或更高版本，直接打开。')
        return releases.bundle(releases.DIST, latest)
    check_space(releases.DIST, source=True)
    with tempfile.TemporaryDirectory(dir=releases.DIST, prefix='.install-') as tmp:
        work = Path(tmp)
        env = environment()
        env.update(TONGZHUO_BUILD_ROOT=tmp, TONGZHUO_MODULE_CACHE=str(work / 'modules'))
        progress('正在准备 Python 环境并编译签名…')
        args = ['/bin/zsh', '-f', releases.HERE / 'build.zsh', releases.bundle(work, releases.VERSION)]
        try:
            subprocess.run(args, cwd=work, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                           check=True, timeout=600)
        except subprocess.SubprocessError as exc:
            raise ReleaseError('编译或签名失败，请检查网络、Xcode 命令行工具和磁盘空间。') from exc
        return releases.publish(work, releases.VERSION)


class Updater:
    """One operation per desktop pipe. Confirmation is bound to its in-memory offer."""
    def __init__(self, offline=False):
        self.offline = offline
        self.lock = threading.Lock()
        self.data = dict(state='idle')

    def status(self):
        with self.lock:
            return dict(self.data)

    def _progress(self, message):
        with self.lock:
            self.data['message'] = message

    def _work(self, offer):
        try:
            if offer:
                if offer['sha']:
                    install(offer['version'], offer['sha'], self._progress)
                releases.verified(releases.DIST, offer['version'])
                result = dict(state='ready', version=offer['version'], ticket=offer['ticket'])
            else:
                result = check(self.offline)
                if result['state'] == 'offer':
                    result.update(ticket=secrets.token_hex(16), current=releases.VERSION, preview=releases.PREVIEW)
        except ReleaseError as exc:
            result = dict(error=str(exc))
        except PermissionError:
            result = dict(error='无法访问 Trio 安装目录，请检查权限。')
        except Exception:
            result = dict(error='应用未通过完整性检查或磁盘不可用，已保留当前版本。')
        with self.lock:
            self.data = result

    def start(self, ticket=None):
        with self.lock:
            if self.data.get('state') in ('checking', 'installing'):
                if ticket is None:
                    return dict(self.data)
                raise ReleaseError('已在更新，请稍候。')
            offer = None
            if ticket is not None:
                if self.data.get('state') != 'offer' or self.data.get('ticket') != ticket:
                    raise ReleaseError('确认已过期，请重新检查更新。')
                offer = self.data
            self.data = (dict(state='installing', message='正在准备更新…') if offer
                         else dict(state='checking', message='正在检查 GitHub 和本机版本…'))
            # A normal exit lets the worker finish cleaning its private temporary directory.
            threading.Thread(target=self._work, args=(offer,), daemon=False).start()
            return dict(self.data)

    def confirmed(self, ticket):
        data = self.status()
        if not ticket or data.get('state') != 'ready' or data.get('ticket') != ticket:
            raise ReleaseError('请先检查并确认要安装的版本。')
        return data['version']
