"""Fetch only the pinned Apple Silicon CLI. Never install it globally."""
import hashlib
import json
import re
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path

GOOGLE_REQUIREMENT = '-R=anchor apple generic and certificate leaf[subject.OU] = "EQHXZ8M8AV"'


def fetch(manifest_path, target, env=None):
    manifest = json.loads(manifest_path.read_bytes())
    url = manifest['url']
    if not (re.fullmatch(r'https://storage\.googleapis\.com/antigravity-public/antigravity-cli/'
                         r'[0-9A-Za-z._-]+/darwin-arm/cli_mac_arm64\.tar\.gz', url)
            and re.fullmatch('[0-9a-f]{128}', manifest['sha512'])):
        raise ValueError('下载地址或摘要不符合 Google 发布格式。')
    target.parent.mkdir(exist_ok=True, mode=0o700)
    if target.exists() or target.is_symlink():
        raise FileExistsError('已存在 agy，未覆盖。')
    with tempfile.TemporaryDirectory(dir=target.parent) as work:
        pkg = Path(work) / 'package.tgz'
        binary = Path(work) / 'agy'
        subprocess.run(['/usr/bin/curl', '--disable', '--proto', '=https', '-fsS', '--max-time', '180',
                        '--connect-timeout', '12', '--max-filesize', '400000000', '-o', pkg, url],
                       check=True, env=env, timeout=190, stdin=subprocess.DEVNULL, stderr=subprocess.PIPE)
        h = hashlib.sha512()
        with pkg.open('rb') as f:
            for chunk in iter(lambda: f.read(1048576), b''):
                h.update(chunk)
        if h.hexdigest() != manifest['sha512']:
            raise ValueError('下载文件校验失败。')
        with tarfile.open(pkg, 'r:gz') as archive:
            item = archive.getmember('antigravity')
            if not item.isfile() or not 0 < item.size < 600000000:
                raise ValueError('下载包中的程序不符合要求。')
            with archive.extractfile(item) as src, binary.open('xb') as out:
                shutil.copyfileobj(src, out)
        binary.chmod(0o700)
        subprocess.run(['/usr/bin/codesign', '--verify', '--strict', GOOGLE_REQUIREMENT, binary],
                       check=True, timeout=30, capture_output=True)
        binary.rename(target)
