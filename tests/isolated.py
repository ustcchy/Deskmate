"""Run the installation suite against a disposable signed build without registering it."""
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile


if __name__=='__main__':
    root=Path(__file__).resolve().parents[1]
    version=plistlib.loads((root/'src/Info.plist').read_bytes())['CFBundleShortVersionString']
    with tempfile.TemporaryDirectory(prefix='desk-check-') as tmp:
        app=Path(tmp)/f'Trio {version}.app'
        env=dict(os.environ,TEST_BUNDLE=str(app),TONGZHUO_BUILD_ROOT=tmp)
        env.setdefault('TONGZHUO_MODULE_CACHE',str(Path(tmp)/'modules'))
        subprocess.run(['/bin/zsh','src/build.zsh',str(app)],cwd=root,env=env,check=True)
        result=subprocess.run([sys.executable,'-B','-m','unittest','discover','-s','tests'],cwd=root,env=env)
        sys.exit(result.returncode)
