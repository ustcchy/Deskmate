"""Make a small source-only installer from a fixed set of inputs, never a checkout snapshot."""
from pathlib import Path
import os
import plistlib
import re
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def pack(output):
    version = plistlib.loads((ROOT / 'src/Info.plist').read_bytes())['CFBundleShortVersionString']
    if not re.fullmatch(r'[0-9]+\.[0-9]+(?:\.[0-9]+)?', version):
        raise ValueError('无法确认安装版本。')
    name = f'Trio-{version}-macOS'
    files = ['安装 Trio.command', '打开 Trio.command', '安装说明.md', 'CHANGELOG.md',
             'tools/install.py', 'tools/mac.json', 'src/main.swift', 'src/DeepSeek.swift',
             'src/icon.swift', 'src/Info.plist']
    files.extend('docs/' + title + '.md' for title in
                 ('使用说明', '主持人研讨', '联合研讨', '模型提示词', '项目管理', 'Gemini历史调研'))
    for item in (ROOT / 'src/bundle.txt').read_text().splitlines():
        if not re.fullmatch(r'(?:web/(?:vendor/)?)?[a-zA-Z0-9][a-zA-Z0-9._-]*', item):
            raise ValueError('应用资源路径有误。')
        files.append('src/' + item)
    dest = output / (name + '.zip')
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        staged = Path(tmp) / dest.name
        with zipfile.ZipFile(staged, 'x', zipfile.ZIP_DEFLATED) as package:
            for path in files:
                source = ROOT / path
                if not source.is_file() or source.resolve() != source or source.stat().st_size > 8 * 1024**2:
                    raise ValueError('安装文件不完整或含链接。')
                entry = zipfile.ZipInfo(name + '/' + path)
                entry.external_attr = (0o100755 if path.endswith('.command') else 0o100644) << 16
                package.writestr(entry, source.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
        os.link(staged, dest)
    return dest


if __name__ == '__main__':
    try:
        print(pack(ROOT))
    except FileExistsError:
        raise SystemExit('已有同版本安装包，未覆盖。')
