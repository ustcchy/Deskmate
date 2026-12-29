"""Publish only previously compiled, verified release assets for an existing public tag."""
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from share import ROOT, OUTPUT, APP_IMAGES, ASSETS, verify
from updater import INDEX_NAME, REPO

ASSET = APP_IMAGES[0]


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
    with tempfile.TemporaryDirectory(prefix='trio-release-') as tmp:
        manifest = verify()
        index = Path(tmp) / INDEX_NAME
        index.write_text(json.dumps(release_index(version, head), separators=(',', ':')))
        base = f'https://github.com/{REPO}/releases/download/{tag}/'
        checks = '\n'.join(f'- `{name}`  `{manifest["assets"][name]["sha256"]}`' for name in APP_IMAGES)
        assets = [str(OUTPUT/name) for name in ASSETS]
        windows_note = ''
        if os.environ.get('TRIO_WINDOWS_RELEASE_DIR'):
            import windows
            archive, checksum = windows.release(windows.OUTPUT, version)
            assets.append(str(archive))
            checks += f'\n- `{archive.name}`  `{checksum}`'
            windows_note = (f'**[Windows 10 / 11 x64 · ZIP]({base}{archive.name})**　'
                            f'[安装与登录](https://github.com/{REPO}/blob/{tag}/docs/Windows.md)\n\n'
                            '全部解压后打开 Trio.exe，需 .NET Framework 4.8 和 WebView2。Windows 包未做发布者代码签名。\n\n')
        notes = (windows_note + f'**[下载 Trio {version} · Mac 安装包（DMG）]({base}{ASSET})**\n\n'
                 '适用于 Apple 芯片的 Mac，需 macOS 13 或更新版本。双击 DMG，把 **Trio.app** 拖到「应用程序」，'
                 '推出磁盘映像，再从「应用程序」打开。无需编译。如需 Gemini，请先准备本机 Antigravity CLI（agy）。\n\n'
                 f'原独立讨论库用户请下载 [Trio Local（DMG）]({base}{APP_IMAGES[1]})，拖入 **Trio Local.app**。'
                 '首次安装请选择上方普通版。Mac ZIP 供应用内更新使用。\n\n'
                 '应用已在本机签名，未经 Apple 公证。'
                 f'[安装与登录说明](https://github.com/{REPO}/blob/{tag}/安装说明.md)\n\n'
                 f'### 更新内容\n\n{changes.strip()}\n\n### SHA-256\n\n{checks}\n')
        subprocess.run([gh, 'release', 'create', tag, *assets, str(index), '--repo', REPO,
                        '--verify-tag', '--latest', '--title', 'Trio ' + title, '--notes-file', '-'],
                       input=notes, text=True, check=True)
        print(f'https://github.com/{REPO}/releases/latest/download/{ASSET}')
        print(checks)


if __name__ == '__main__':
    publish()
