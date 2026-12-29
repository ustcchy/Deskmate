"""Exercise both release gates without calling Git, GitHub or any compiler."""
import json
import os
from pathlib import Path
import plistlib
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
import github_release as release
import share
import windows


@patch.dict(os.environ, TRIO_WINDOWS_RELEASE_DIR='')
class JointRelease(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        version = windows.VERSION
        (root/'src').mkdir()
        (root/'src/Info.plist').write_bytes(plistlib.dumps(dict(
            CFBundleShortVersionString=version, DeskProductVersion=version)))
        (root/'CHANGELOG.md').write_text(f'## {version} · 测试\n')
        self.win = root/'dist'/version
        self.win.mkdir(parents=True)
        self.archive = self.win/windows.NAME
        self.archive.write_bytes(b'Windows')
        self.receipt = dict(version=version, inputs=windows.inputs(), **share.checksum(self.archive))
        self.record = self.win/'windows-release.json'
        self.record.write_text(json.dumps(self.receipt))
        for name in share.ASSETS:
            (root/name).write_bytes(name.encode())
        manifest = root/'macos-release.json'
        manifest.write_text(json.dumps(dict(version=version, inputs=share.build_inputs(),
            assets={name:share.checksum(root/name) for name in share.ASSETS})))

        def mock(target, key, *args, **kwargs):
            p = patch.object(target, key, *args, **kwargs)
            self.addCleanup(p.stop)
            return p.start()

        mock(release, 'ROOT', root)
        mock(release, 'OUTPUT', root)
        mock(share, 'MANIFEST', manifest)
        mock(windows, 'OUTPUT', self.win)
        mock(release, 'git', side_effect=['abc', '', 'abc',
            f'abc refs/heads/main\nabc refs/tags/v{version}^{{}}'])
        mock(release, 'release_index', return_value={})
        self.upload = mock(release.subprocess, 'run')
        self.mac = root/share.APP_IMAGES[1]

    def test_default_release_includes_both_platforms(self):
        with patch('builtins.print'):
            release.publish()
        self.upload.assert_called_once()
        args = self.upload.call_args.args[0]
        self.assertEqual([Path(p).name for p in args[4:args.index('--repo')]],
                         [*share.ASSETS, windows.NAME, release.INDEX_NAME])
        self.assertIn(self.receipt['sha256'], self.upload.call_args.kwargs['input'])

    def assert_blocked(self):
        with self.assertRaises(ValueError):
            release.publish()
        self.upload.assert_not_called()

    def test_missing_windows_package_blocks_release(self):
        self.archive.rename(self.win/'missing')
        self.assert_blocked()

    def test_mismatched_windows_version_blocks_release(self):
        self.record.write_text(json.dumps(dict(self.receipt, version='0.0')))
        self.assert_blocked()

    def test_stale_windows_sources_block_release(self):
        with patch.object(windows, 'inputs', return_value='changed'):
            self.assert_blocked()

    def test_stale_mac_sources_block_release(self):
        with patch.object(share, 'build_inputs', return_value='changed'):
            self.assert_blocked()

    def test_damaged_mac_package_blocks_release(self):
        self.mac.write_bytes(b'changed')
        self.assert_blocked()
