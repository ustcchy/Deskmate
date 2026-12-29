"""Compile and verify both Mac editions before publishing a release."""
import hashlib
import json
import os
from pathlib import Path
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
    for name in APP_ARCHIVES:
        asset = folder/name
        if asset.is_symlink() or checksum(asset) != manifest['assets'][name]:
            raise ValueError('发布包的大小或摘要与提交记录不符。')
    return manifest


def write_app(app, dest):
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
    with tempfile.TemporaryDirectory(dir=dest.parent) as extract:
        subprocess.run(['/usr/bin/ditto','-x','-k',dest,extract], check=True)
        subprocess.run(['/usr/bin/codesign','--verify','--deep','--strict',Path(extract)/app.name], check=True)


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
                subprocess.run(['/usr/bin/codesign','--force','--sign','-','--timestamp=none',app], check=True)
            write_app(app, dist/name)
        if build_inputs() != inputs:
            raise ValueError('构建期间源码已变化，未发布。')
        manifest = dict(version=VERSION, inputs=inputs, assets={n:checksum(dist/n) for n in APP_ARCHIVES})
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
