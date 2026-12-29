"""Compile and verify both Mac editions before publishing a release."""
import hashlib
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from releases import VERSION, version_key
from updater import APP_ARCHIVES

MANIFEST = ROOT / 'tools/macos-release.json'
OUTPUT = Path(os.environ.get('TRIO_RELEASE_DIR', ROOT / '.build/releases' / VERSION)).resolve()
APP_IMAGES = tuple(name[:-4] + '.dmg' for name in APP_ARCHIVES)
ASSETS = APP_IMAGES + APP_ARCHIVES


def build_inputs():
    names = ['src/'+name for name in (ROOT/'src/bundle.txt').read_text().splitlines()]
    names += ['src/'+name for name in ('DeepSeek.swift','main.swift','icon.swift','Info.plist')]
    names += ['tools/python_runtime.py','tools/share.py']
    digest = hashlib.sha256()
    for name in sorted(names):
        path = ROOT / name
        if path.resolve() != path or not path.is_file():
            raise ValueError('构建文件缺失或含链接。')
        digest.update(name.encode() + b'\0' + hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def checksum(path):
    data = path.read_bytes()
    return dict(size=len(data), sha256=hashlib.sha256(data).hexdigest())


def verify(folder=OUTPUT):
    manifest = json.loads(MANIFEST.read_bytes())
    if manifest['version'] != VERSION or manifest['inputs'] != build_inputs():
        raise ValueError('应用版本或源码已变化，请重新编译。')
    if set(manifest['assets']) != set(ASSETS):
        raise ValueError('发布清单与安装和更新包不匹配。')
    for name in ASSETS:
        asset = folder/name
        if asset.is_symlink() or not asset.is_file() or checksum(asset) != manifest['assets'][name]:
            raise ValueError('发布包的大小或摘要与提交记录不符。')
    return manifest


def check_image(image, archive, local):
    """Mount only our freshly built image. Compare the app to the signed updater payload."""
    tool = '/usr/bin/hdiutil'
    subprocess.run([tool, 'verify', '-quiet', image], check=True)
    with tempfile.TemporaryDirectory(dir=image.parent) as tmp:
        root = Path(tmp)
        subprocess.run([tool, 'attach', '-readonly', '-nobrowse', '-noautoopen',
                        '-mountpoint', root, '-quiet', image], check=True)
        try:
            app = root / ('Trio Local.app' if local else 'Trio.app')
            visible = {p.name for p in root.iterdir() if not p.name.startswith('.')}
            if (visible != {app.name, 'Applications'} or app.is_symlink() or
                    os.readlink(root / 'Applications') != '/Applications'):
                raise ValueError('磁盘映像中的应用或安装快捷方式有误。')
            info = plistlib.loads((app/'Contents/Info.plist').read_bytes())
            identifier = 'local.tongzhuo.Desk' + ('.Preview' if local else '')
            if (info['CFBundleIdentifier'] != identifier or info['CFBundleShortVersionString'] != VERSION
                    or info['DeskProductVersion'] != VERSION or info['CFBundleDisplayName'] != app.stem):
                raise ValueError('磁盘映像中的应用名称、版本或讨论库标识不符。')
            subprocess.run(['/usr/bin/codesign','--verify','--deep','--strict',app], check=True)
            with zipfile.ZipFile(archive) as package:
                pending = set(package.namelist())
                for path in app.rglob('*'):
                    if path.is_symlink():
                        raise ValueError('磁盘映像中的应用不能包含链接。')
                    if path.is_dir():
                        continue
                    name = 'Trio.app/' + path.relative_to(app).as_posix()
                    if name not in pending or path.read_bytes() != package.read(name):
                        raise ValueError('磁盘映像与更新包中的文件不一致。')
                    pending.remove(name)
                if pending:
                    raise ValueError('磁盘映像中的应用缺少文件。')
        finally:
            subprocess.run([tool, 'detach', '-quiet', root], check=True)


def write_app(app, dest, image, local):
    subprocess.run(['/usr/bin/codesign','--verify','--deep','--strict',app], check=True)
    with zipfile.ZipFile(dest, 'x', zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(app.rglob('*')):
            if path.is_symlink():
                raise ValueError('应用包不能包含链接。')
            if path.is_dir():
                continue
            if not path.is_file() or path.name in ('.DS_Store','agy','agy.json'):
                raise ValueError('发现预期外的应用文件。')
            data = path.read_bytes()
            if str(Path.home()).encode() in data or str(ROOT).encode() in data:
                raise ValueError('应用含本机路径，请检查 '+path.name)
            item = zipfile.ZipInfo(path.relative_to(app.parent).as_posix())
            item.external_attr = (0o100755 if path.stat().st_mode & 0o111 else 0o100644) << 16
            archive.writestr(item, data, compress_type=zipfile.ZIP_DEFLATED)
    # The DMG gets only the exact, verified ZIP contents and an Applications link.
    with tempfile.TemporaryDirectory(dir=dest.parent) as extract:
        subprocess.run(['/usr/bin/ditto','-x','-k',dest,extract], check=True)
        stage = Path(extract)
        staged_app = stage/app.name
        if local:
            staged_app = staged_app.rename(stage/'Trio Local.app')
        subprocess.run(['/usr/bin/codesign','--verify','--deep','--strict',staged_app], check=True)
        (stage/'Applications').symlink_to('/Applications', target_is_directory=True)
        subprocess.run(['/usr/bin/hdiutil', 'create', '-volname', staged_app.stem,
                        '-srcfolder', stage, '-format', 'UDZO', '-fs', 'HFS+', '-quiet', image], check=True)
    check_image(image, dest, local)
    print('已验证安装映像和更新包', image.name, dest.name, flush=True)


def pack():
    version_key(VERSION)
    inputs = build_inputs()
    OUTPUT.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.path.lexists(OUTPUT):
        raise FileExistsError(OUTPUT)
    with tempfile.TemporaryDirectory(dir=OUTPUT.parent, prefix='build-') as tmp:
        work = Path(tmp)
        dist = work/'archives'
        dist.mkdir()
        app = work/'Trio.app'
        env = dict(os.environ,TONGZHUO_BUILD_ROOT=tmp,TONGZHUO_MODULE_CACHE=str(work/'modules'))
        subprocess.run(['/bin/zsh','-f',ROOT/'src/build.zsh',app], env=env, check=True)
        for local,name in enumerate(APP_ARCHIVES):
            if local:
                subprocess.run(['/usr/bin/plutil','-replace','CFBundleIdentifier','-string',
                                'local.tongzhuo.Desk.Preview',app/'Contents/Info.plist'], check=True)
                subprocess.run(['/usr/bin/plutil','-replace','CFBundleDisplayName','-string',
                                'Trio Local',app/'Contents/Info.plist'], check=True)
                subprocess.run(['/usr/bin/codesign','--force','--sign','-','--timestamp=none',app], check=True)
            write_app(app, dist/name, dist/APP_IMAGES[local], bool(local))
        if build_inputs() != inputs:
            raise ValueError('构建期间源码已变化，未发布。')
        manifest = dict(version=VERSION, inputs=inputs, assets={n:checksum(dist/n) for n in ASSETS})
        dist.rename(OUTPUT)
        with tempfile.NamedTemporaryFile('w',dir=MANIFEST.parent,delete=False) as staged:
            json.dump(manifest,staged,indent=2)
            staged.write('\n')
        os.replace(staged.name,MANIFEST)
        verify()
        print(OUTPUT)


if __name__ == '__main__':
    os.umask(0o077)
    try:
        pack()
    except FileExistsError as exc:
        raise SystemExit(f'已有同名文件或目录，未覆盖。{exc}')
