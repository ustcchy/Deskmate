"""Fetch the pinned, signed Google CLI into the build directory, without a global install."""
import hashlib
import json
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

here=Path(__file__).resolve().parent
target=here.parent/'.runtime'/'agy'
target.parent.mkdir(exist_ok=True,mode=0o700)
manifest=json.loads((here/'mac.json').read_bytes())
url=urlsplit(manifest['url'])
if not (url.scheme=='https' and url.hostname=='storage.googleapis.com' and
        url.path.startswith('/antigravity-public/antigravity-cli/') and url.path.endswith('/darwin-arm/cli_mac_arm64.tar.gz')):
    raise SystemExit('下载地址不符合 Google 发布路径。')
if target.exists():
    raise SystemExit('已存在 .runtime/agy，未覆盖。')
with tempfile.TemporaryDirectory(dir=target.parent) as work:
    pkg=Path(work)/'package.tgz'
    binary=Path(work)/'agy'
    subprocess.run(['/usr/bin/curl','--proto','=https','-fsS','--max-time','180','--retry','1','-o',str(pkg),manifest['url']],check=True)
    h=hashlib.sha512()
    with pkg.open('rb') as f:
        for chunk in iter(lambda:f.read(1048576),b''):
            h.update(chunk)
    if h.hexdigest()!=manifest['sha512']:
        raise SystemExit('下载文件校验失败。')
    with tarfile.open(pkg,'r:gz') as archive:
        item=archive.getmember('antigravity')
        if not item.isfile() or not 0<item.size<600000000:
            raise SystemExit('下载包中的程序不符合要求。')
        with archive.extractfile(item) as src,binary.open('xb') as out:
            shutil.copyfileobj(src,out)
    binary.chmod(0o700)
    subprocess.run(['/usr/bin/codesign','--verify','--strict','-R=anchor apple generic and certificate leaf[subject.OU] = "EQHXZ8M8AV"',str(binary)],check=True)
    binary.rename(target)
