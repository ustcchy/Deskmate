"""Build-time only. Select a relocatable, pinned ARM64 CPython for the Mac release."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import zipfile

ROOT=Path(__file__).resolve().parents[1]
URL=('https://github.com/astral-sh/python-build-standalone/releases/download/20261215/'
     'cpython-3.12.16%2B20261215-aarch64-apple-darwin-install_only_stripped.tar.gz')
DIGEST='608715a9847420a9928bdf8d2fb8138b85fdd688880a5f957c25513160597255'


def archive():
    dest=Path(os.environ.get('TRIO_PYTHON_ARCHIVE',ROOT/'.runtime'/('python-'+DIGEST[:12]+'.tar.gz')))
    dest.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    def verify(path):
        if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest()!=DIGEST:
            raise ValueError('Python 运行时校验失败。')
    if not dest.exists():
        sys.path.insert(0,str(ROOT/'src'))
        from agents import system_proxy
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            staged=Path(tmp)/'runtime.tgz'
            subprocess.run(['/usr/bin/curl','--disable','--proto','=https','--proto-redir','=https',
                '-fsSL','--max-time','150','--retry','2','--max-filesize','32000000','-o',staged,URL],
                check=True,env=dict(PATH='/usr/bin:/bin',**system_proxy()))
            verify(staged)
            os.link(staged,dest)
    verify(dest)
    return dest


# No pip, external packages, compilers, shells, Tcl/Tk, Python test suite or shared dev environment.
EXTENSIONS=set("""_bisect _blake2 _bz2 _codecs_cn _codecs_hk _codecs_iso2022 _codecs_jp _codecs_kr
    _codecs_tw _contextvars _csv _datetime _decimal _elementtree _heapq _json _lzma _md5 _multibytecodec
    _opcode _pickle _posixsubprocess _queue _random _sha1 _sha2 _sha3 _socket _sqlite3 _struct _uuid
    array binascii cmath fcntl grp math mmap pyexpat resource select unicodedata zlib""".split())


def bundle(target):
    std='python/lib/python3.12/'
    target=Path(target)
    (target/'lib').mkdir(parents=True,exist_ok=False)
    python=target/'bin/python3.12'
    notice=target/'LICENSE.txt'
    with tarfile.open(archive()) as sources,zipfile.ZipFile(target/'lib/python312.zip','x',zipfile.ZIP_DEFLATED) as stdlib:
        for item in sources:
            if not item.isfile() or '..' in item.name.split('/'):
                continue
            name=item.name
            if name=='python/bin/python3.12':
                dest=python
            elif name==std+'LICENSE.txt':
                dest=notice
            elif name.startswith(std):
                rel=name[len(std):]
                if rel.startswith('lib-dynload/') and rel.endswith('.so') and Path(rel).name.split('.')[0] in EXTENSIONS:
                    dest=target/'lib/python3.12'/rel
                elif rel.endswith('.py') and rel.split('/')[0] not in {
                    'site-packages','test','tests','ensurepip','idlelib','tkinter','turtledemo','venv','unittest','pydoc_data'}:
                    stdlib.writestr(rel,sources.extractfile(item).read())
                    continue
                else:
                    continue
            else:
                continue
            dest.parent.mkdir(parents=True,exist_ok=True)
            with dest.open('xb') as out:
                out.write(sources.extractfile(item).read())
            if dest!=notice:
                dest.chmod(0o755)
                subprocess.run(['/usr/bin/codesign','--verify','--strict',dest],check=True)
    if not notice.exists():
        raise RuntimeError('Missing CPython license')
    test='import sys,sqlite3,hashlib,json,plistlib,datetime,zipfile,urllib.parse,subprocess; assert sys.prefix==sys.argv[1],sys.path;print(sys.version.split()[0])'
    subprocess.run([python,'-IBS','-c',test,target.resolve()],env={'PATH':'/usr/bin:/bin'},check=True)


if __name__=='__main__':
    if len(sys.argv)==2:
        bundle(sys.argv[1])
    else:
        print(archive())
