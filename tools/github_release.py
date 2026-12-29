"""Publish only the shareable installer for a version already pushed to the public repository."""
import hashlib
import json
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from share import ROOT, pack

REPO = 'ustcchy/Deskmate'
ASSET = 'Deskmate-macOS-arm64.zip'


def git(*args):
    return subprocess.check_output(['git', '-C', ROOT, *args], text=True).strip()


def release_index(version, head):
    # Match the GitHub trees API format. The client compares the exact set of build inputs.
    tree = []
    entries = git('ls-tree', '-rz', head, '--', 'src', 'tools/mac.json')
    for line in entries.rstrip('\0').split('\0'):
        meta, name = line.split('\t', 1)
        mode, kind, sha = meta.split()
        if kind != 'blob' or mode not in ('100644', '100755'):
            raise SystemExit('构建文件含链接或特殊对象，未发布。')
        tree.append(dict(path=name, mode=mode, type=kind, sha=sha))
    return dict(repository=REPO, version=version, commit=head, truncated=False, tree=tree)


def publish():
    info = plistlib.loads((ROOT / 'src/Info.plist').read_bytes())
    version = info['CFBundleShortVersionString']
    if not re.fullmatch(r'[0-9]+\.[0-9]+(?:\.[0-9]+)?', version) or version != info['DeskProductVersion']:
        raise SystemExit('请先核对版本号。')
    tag = 'v' + version
    head = git('rev-parse', 'HEAD')
    if git('status', '--porcelain') or git('rev-parse', tag + '^{commit}') != head:
        raise SystemExit('请在干净的发布提交上运行，并核对版本标签。')
    remote = git('ls-remote', 'https://github.com/' + REPO + '.git',
                 'refs/heads/main', 'refs/tags/' + tag + '^{}')
    refs = {ref: sha for sha, ref in (line.split() for line in remote.splitlines())}
    if refs.get('refs/heads/main') != head or refs.get('refs/tags/' + tag + '^{}') != head:
        raise SystemExit('公开 main 和带注释的版本标签必须都指向当前提交。')
    sections = re.split(r'(?m)^##[ \t]+', (ROOT / 'CHANGELOG.md').read_text())
    if len(sections) < 2 or not sections[1].startswith(version + ' · '):
        raise SystemExit('请先在版本记录顶部写入这一版的更新说明。')
    title, _, changes = sections[1].strip().partition('\n')
    gh = shutil.which('gh') or str(Path.home() / '.local/bin/gh')
    with tempfile.TemporaryDirectory(prefix='desk-release-') as tmp:
        package = pack(Path(tmp))
        with zipfile.ZipFile(package) as archive:
            for item in archive.namelist():
                path = item.split('/', 1)[1]
                original = subprocess.check_output(['git', '-C', ROOT, 'show', head + ':' + path])
                if archive.read(item) != original:
                    raise SystemExit('安装包与发布提交的文件不一致。')
        index = Path(tmp) / 'Deskmate-update.json'
        index.write_text(json.dumps(release_index(version, head), separators=(',', ':')))
        asset = package.with_name(ASSET)
        package.rename(asset)
        checksum = hashlib.sha256(asset.read_bytes()).hexdigest()
        notes = (f'[下载 Trio {version} · Mac 源码安装包](https://github.com/{REPO}/releases/download/{tag}/{ASSET})\n\n'
                 '适用于 Apple 芯片的 Mac，需 macOS 13 或更新版本。解压后双击 **安装 Trio.command**。'
                 '如果提示安装 Apple 命令行工具，装好后再双击一次。首次安装需联网下载依赖并在本机编译。'
                 '以后可在研讨窗口左下角点「更新」。\n\n'
                 f'[安装与登录说明](https://github.com/{REPO}/blob/{tag}/安装说明.md)\n\n'
                 f'### 更新内容\n\n{changes.strip()}\n\nSHA-256 `{checksum}`\n')
        subprocess.run([gh, 'release', 'create', tag, str(asset), str(index), '--repo', REPO,
                        '--verify-tag', '--latest', '--title', 'Trio ' + title, '--notes-file', '-'],
                       input=notes, text=True, check=True)
        print(f'https://github.com/{REPO}/releases/latest/download/{ASSET}')
        print('SHA-256', checksum)


if __name__ == '__main__':
    publish()
