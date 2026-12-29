"""One-time migration for a 2.7 installation still looking in the checkout."""
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
import releases

LABEL = '2.7.1'


def install():
    old = ROOT / 'dist'
    releases.verified(old, '2.7')
    latest = releases.latest(releases.DIST)
    if not latest or releases.version_key(latest) < releases.version_key(LABEL):
        raise releases.ReleaseError('请先在用户应用程序目录中安装 2.7.1 或更高版本。')
    target = releases.bundle(old, LABEL)
    receipt = old / '.releases' / LABEL
    if target.exists() or target.is_symlink() or receipt.exists() or receipt.is_symlink():
        releases.verified(old, LABEL)
        return target
    # Only the transition package is registered in the old directory.
    # No model clients, user data or project-specific absolute paths are copied.
    cache = Path(os.environ.get('TONGZHUO_MODULE_CACHE', ROOT / '.build/modules'))
    cache.mkdir(parents=True, exist_ok=True)
    (ROOT / '.build').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / '.build') as tmp:
        app = releases.bundle(Path(tmp), LABEL)
        contents = app / 'Contents'
        resources = contents / 'Resources/app'
        resources.mkdir(parents=True)
        (contents / 'MacOS').mkdir()
        info = dict(CFBundleIdentifier=releases.IDENTIFIER, CFBundleExecutable='Tongzhuo',
                    CFBundlePackageType='APPL', CFBundleName='Trio 更新', LSUIElement=True,
                    CFBundleVersion='15', CFBundleShortVersionString=LABEL,
                    LSMinimumSystemVersion='13.0')
        (contents / 'Info.plist').write_bytes(plistlib.dumps(info))
        shutil.copyfile(ROOT / 'src/releases.py', resources / 'releases.py')
        flags = ['-D', 'DESK_TEST'] if releases.IDENTIFIER == 'local.tongzhuo.LocalTest' else []
        subprocess.run(['/usr/bin/xcrun', 'swiftc', '-swift-version', '5', '-O',
                        '-target', 'arm64-apple-macosx13.0', '-module-cache-path', cache,
                        *flags, ROOT / 'tools/LegacyUpdate.swift', '-o', contents / 'MacOS/Tongzhuo'],
                       check=True)
        subprocess.run(['/usr/bin/codesign', '--sign', '-', '--timestamp=none', app], check=True)
        subprocess.run(['/usr/bin/codesign', '--verify', '--deep', '--strict', app], check=True)
        subprocess.run(['/bin/mv', '-n', app, target], check=True)
        if app.exists():
            raise releases.ReleaseError('升级入口已存在，未覆盖。')
        releases.register(old, LABEL)
    return releases.verified(old, LABEL)


if __name__ == '__main__':
    os.umask(0o077)
    print(install())
