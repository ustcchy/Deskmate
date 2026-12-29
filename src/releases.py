"""Signed local builds. Only the builder records a release. Never take launch paths from the UI."""
import os
import plistlib
import re
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
IN_BUNDLE = HERE.parent.name == "Resources" and HERE.parent.parent.name == "Contents"
CURRENT = HERE.parents[2] if IN_BUNDLE else None
INFO = (CURRENT / "Contents" if CURRENT else HERE) / "Info.plist"
with INFO.open("rb") as fp:
    _info = plistlib.load(fp)
VERSION = _info["CFBundleShortVersionString"]
IDENTIFIER = _info["CFBundleIdentifier"]
PRODUCT_VERSION = _info.get("DeskProductVersion", VERSION)
PREVIEW = IDENTIFIER == 'local.tongzhuo.Desk.Preview'


def release_dir(home):
    # The checkout and any manually copied app may be inside Documents.
    # Neither location is a source of installed builds or receipts.
    legacy = home / "Applications" / ("同桌试用" if PREVIEW else "同桌")
    # Updates from 4.1 use that release's builder, filename and signed receipt.
    if os.path.lexists(legacy):
        return legacy
    return home / "Applications" / ("Trio Local" if PREVIEW else "Trio")


DIST = release_dir(Path.home())


class ReleaseError(Exception):
    pass


def version_key(label):
    if not isinstance(label, str) or not re.fullmatch(r"(?:0|[1-9]\d{0,5})(?:\.(?:0|[1-9]\d{0,5})){1,2}", label, re.ASCII):
        raise ReleaseError("不支持这个版本号。")
    parts = tuple(map(int, label.split(".")))
    return parts + (0,) * (3 - len(parts))


def bundle(folder, label):
    version = version_key(label)
    # Keep receipts for builds written by the old installer usable. New downloads
    # use Trio even when the user has a pre-existing installation directory.
    if DIST.name in ("同桌", "同桌试用"):
        legacy = folder / f"同桌 {label}.app"
        if version < (4, 4, 3) or os.path.lexists(legacy):
            return legacy
    return folder / f"Trio {label}.app"


def _local(path, directory):
    if path == DIST and path.parent.is_symlink():
        raise ReleaseError("Trio 的应用程序目录不能使用符号链接。")
    info = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    if not kind(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise ReleaseError("应用或更新记录的路径、所有者或写入权限有误。")


def build_target(label=VERSION):
    """Only the builder creates the user's install directory."""
    if DIST.parent.is_symlink() or DIST.is_symlink():
        raise ReleaseError("Trio 的安装目录不能使用符号链接。")
    DIST.mkdir(mode=0o700, parents=True, exist_ok=True)
    _local(DIST, True)
    records = DIST / ".releases"
    if records.is_symlink() or records.exists():
        _local(records, True)
    return bundle(DIST, label)


def _fingerprint(app, label):
    _local(app, True)
    if app.name != bundle(app.parent, label).name or any(p.is_symlink() for p in app.rglob("*")):
        raise ReleaseError("更新包名称有误或含文件链接。")
    with (app / "Contents/Info.plist").open("rb") as fp:
        info = plistlib.load(fp)
    if (info.get("CFBundleIdentifier") != IDENTIFIER or info.get("CFBundleShortVersionString") != label
            or info.get("CFBundleExecutable") != "Tongzhuo" or info.get("CFBundlePackageType") != "APPL"
            or not os.access(app / "Contents/MacOS/Tongzhuo", os.X_OK)):
        raise ReleaseError("更新包与 Trio 的应用标识或版本不符。")
    subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", app],
                   capture_output=True, check=True, timeout=20)
    meta = subprocess.run(["/usr/bin/codesign", "-d", "--verbose=4", app],
                          capture_output=True, check=True, timeout=5)
    digest = re.search(rb"^CandidateCDHashFull sha256=([0-9a-f]{64})$", meta.stderr, re.M)
    if not digest:
        raise ReleaseError("无法读取 Trio 的本机签名。")
    return digest[1]


def register(folder, label):
    """Called by the builder. A partial receipt is never eligible."""
    app = bundle(folder, label)
    _local(folder, True)
    digest = _fingerprint(app, label)
    records = folder / ".releases"
    records.mkdir(mode=0o700, exist_ok=True)
    _local(records, True)
    with (records / label).open("xb") as fp:
        fp.write(digest)


def publish(staging, label):
    """Publish a signed build on the same volume, without replacing any existing item."""
    target = build_target(label)
    register(staging, label)
    records = DIST / ".releases"
    records.mkdir(mode=0o700, exist_ok=True)
    _local(records, True)
    receipt = records / label
    # Exclusive reservation. A receipt without its matching app is never launchable.
    staged_receipt = staging / ".releases" / label
    os.link(staged_receipt, receipt)
    try:
        if os.path.lexists(target):
            raise FileExistsError("已存在同名应用。")
        os.rename(bundle(staging, label), target)
    except OSError:
        if receipt.samefile(staged_receipt):
            receipt.unlink()
        raise
    return target


def verified(folder, label):
    app = bundle(folder, label)
    receipt = folder / ".releases" / label
    _local(folder, True)
    _local(receipt.parent, True)
    _local(receipt, False)
    with receipt.open("rb") as fp:
        expected = fp.read(65)
    if len(expected) != 64 or expected != _fingerprint(app, label):
        raise ReleaseError("更新包与构建记录不符。")
    return app


def latest(folder, newer_than=None, *, missing_ok=False):
    """A stray .app or an unregistered work in progress must not become an update."""
    records = folder / ".releases"
    try:
        _local(folder, True)
        _local(records, True)
    except FileNotFoundError as exc:
        if missing_ok:
            return None
        raise ReleaseError("没有找到本机构建记录。请先运行 make build 安装 Trio。") from exc
    floor = version_key(newer_than) if newer_than else (-1,)
    candidates = []
    for record in records.iterdir():
        try:
            key = version_key(record.name)
        except ReleaseError:
            continue
        if key <= floor:
            continue
        app = bundle(folder, record.name)
        if app.is_symlink():
            raise ReleaseError("更新包不能使用符号链接。")
        if app.exists():
            candidates.append((key, record.name))
    if not candidates:
        return None
    label = max(candidates)[1]
    verified(folder, label)
    return label


def launch(app):
    subprocess.run(["/usr/bin/open", app], check=True, timeout=12,
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def retire_older(current, active):
    """Only a managed installation may clean up other verified releases."""
    if current != bundle(DIST, VERSION):
        return []
    folder = DIST
    # Do not resolve paths to running copies outside the managed directory.
    protected = {Path(p) for p in active}
    if any(p.parent != folder for p in protected):
        return []
    # A single installed release needs no startup signature scan or cleanup.
    _local(folder, True)
    records = folder / ".releases"
    _local(records, True)
    older = []
    for record in records.iterdir():
        try:
            if version_key(record.name) < version_key(VERSION):
                older.append(record)
        except ReleaseError:
            continue
    if not older or latest(folder) != VERSION:
        return []
    removed = []
    for record in older:
        try:
            app = verified(folder, record.name)
            if app in protected:
                continue
            shutil.rmtree(app)
            record.unlink()
            removed.append(record.name)
        except (ReleaseError, OSError, ValueError, subprocess.SubprocessError):
            continue  # Keep unrecognized or modified builds for manual review.
    return removed


def relaunch(parent, label):
    # This is the old window's pipe process, after closing clients and the database.
    # Launch Services must not redirect the request to the still-running old bundle.
    if not CURRENT or version_key(label) <= version_key(VERSION):
        return
    end = time.monotonic() + 30
    while os.getppid() == parent:
        if time.monotonic() >= end:
            return
        time.sleep(0.08)
    try:
        launch(verified(DIST, label))
    except (ReleaseError, OSError, ValueError, subprocess.SubprocessError):
        launch(CURRENT)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        if sys.argv[1:] == ["target"] and not IN_BUNDLE:
            print(build_target())
        elif sys.argv[1:] == ["register"]:
            register(DIST, VERSION)
        elif sys.argv[1:2] == ["retire"] and CURRENT:
            retire_older(CURRENT, sys.argv[2:])
        elif sys.argv[1:] == ["verify"]:
            print(verified(DIST, VERSION))
        elif sys.argv[1:] == ["open"]:
            label = latest(DIST)
            if label is None:
                raise ReleaseError("尚未构建 Trio，请先运行 make build。")
            launch(bundle(DIST, label))
        else:
            raise SystemExit("用法：releases.py target | register | verify | open")
    except (ReleaseError, OSError, ValueError, subprocess.SubprocessError) as exc:
        raise SystemExit("无法登记或打开 Trio，请检查本机构建及签名。 " + str(exc))
