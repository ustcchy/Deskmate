"""No public network, actual user installation, client logins or model calls."""
import hashlib
import io
import json
import os
import plistlib
from pathlib import Path
import stat
import sys
import tarfile
import tempfile
import threading
import time
import unittest
from unittest.mock import patch, Mock
import zipfile

SRC = Path(__file__).resolve().parents[1] / 'src'
sys.path.insert(0, str(SRC))
import official
import releases
import updater
from releases import ReleaseError

SHA = 'a' * 40
NEXT = '50.10'


def tag(name, sha=SHA):
    return {'name': name, 'commit': {'sha': sha}}


def archive(extra=None, version=NEXT, comment=SHA, links=False):
    stream = io.BytesIO()
    prefix = 'Trio-' + SHA + '/'
    info = plistlib.loads((SRC / 'Info.plist').read_bytes())
    info.update(CFBundleShortVersionString=version, DeskProductVersion=version)
    files = {f'src/{name}': b'' for name in (SRC / 'bundle.txt').read_text().splitlines()}
    files['src/Info.plist'] = plistlib.dumps(info)
    files['src/bundle.txt'] = (SRC / 'bundle.txt').read_bytes()
    files['tools/mac.json'] = b'{}'
    files['README.md'] = b'not an install input'
    files.update(extra or {})
    with zipfile.ZipFile(stream, 'w') as z:
        z.comment = comment.encode()
        for name, value in files.items():
            z.writestr(prefix + name, value)
        if links:
            entry = zipfile.ZipInfo(prefix + 'src/alias.py')
            entry.external_attr = (stat.S_IFLNK | 0o777) << 16
            z.writestr(entry, '../../outside')
    return stream.getvalue()


class SourceUpdate(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.dist = self.root / 'Applications/同桌'
        for attr, value in [('DIST', self.dist), ('CURRENT', self.root / 'old.app')]:
            context = patch.object(releases, attr, value)
            context.start()
            self.addCleanup(context.stop)

    def test_first_install_client_requires_google_url_digest_and_signature(self):
        manifest = json.loads((SRC.parent / 'tools/mac.json').read_bytes())
        info = self.root / 'mac.json'
        binary = self.root / 'agy'
        payload = io.BytesIO()
        with tarfile.open(fileobj=payload, mode='w:gz') as t:
            entry = tarfile.TarInfo('antigravity')
            entry.size = 5
            t.addfile(entry, io.BytesIO(b'tests'))
        body = payload.getvalue()

        def run(args, **opts):
            if args[0] == '/usr/bin/curl':
                self.assertEqual(args[-1], manifest['url'])
                Path(args[args.index('-o')+1]).write_bytes(body)
            else:
                self.assertEqual(args[0], '/usr/bin/codesign')
                self.assertIn(official.GOOGLE_REQUIREMENT, args)

        with patch.object(official.subprocess, 'run', side_effect=run) as call:
            info.write_text(json.dumps(dict(manifest, url='https://example.invalid/client')))
            with self.assertRaises(ValueError):
                official.fetch(info, binary)
            call.assert_not_called()
            info.write_text(json.dumps(manifest))
            with self.assertRaisesRegex(ValueError, '校验'):
                official.fetch(info, binary)
            self.assertFalse(binary.exists())
            info.write_text(json.dumps(dict(manifest, sha512=hashlib.sha512(body).hexdigest())))
            official.fetch(info, binary)
            self.assertEqual(call.call_count, 3)
            self.assertEqual(binary.read_bytes(), b'tests')
            self.assertTrue(os.access(binary, os.X_OK))
            with self.assertRaises(FileExistsError):
                official.fetch(info, binary)

    def test_rate_limit_uses_release_attachment_without_changing_proxy_or_target(self):
        manifest = dict(repository=updater.REPO, version=NEXT, commit=SHA, truncated=False, tree=[
            dict(path='src/desk.py', mode='100644', type='blob', sha='e69de29bb2d1d6434b8b29ae775ad8c2e48c5391')])
        (self.root / 'src').mkdir()
        (self.root / 'src/desk.py').touch()

        def get(url, *_):
            if url.startswith('https://api.github.com/'):
                raise updater.GitHubUnavailable('rate limit')
            self.assertEqual(url, 'https://github.com/ustcchy/Trio/releases/latest/download/Trio-update.json')
            return json.dumps(manifest)

        with patch.object(updater, 'download', side_effect=get):
            self.assertEqual(updater.latest_tag(), (NEXT, SHA))
            updater.verify_sources(self.root, SHA)
            (self.root / 'src/desk.py').write_bytes(b'changed')
            with self.assertRaisesRegex(ReleaseError, '不一致'):
                updater.verify_sources(self.root, SHA)
            with self.assertRaisesRegex(ReleaseError, '变化'):
                updater.verify_sources(self.root, 'b'*40)

    def test_repo_rename_uses_only_the_fixed_release_index(self):
        replies = [dict(message='Moved Permanently', url='https://example.invalid/'),
                   dict(repository='ustcchy/Trio', version=NEXT, commit=SHA, truncated=False, tree=[{}])]
        with patch.object(updater, 'download', side_effect=list(map(json.dumps, replies))) as get:
            self.assertEqual(updater.latest_tag(), (NEXT, SHA))
            self.assertEqual([c.args[0] for c in get.call_args_list], [
                'https://api.github.com/repos/ustcchy/Trio/tags?per_page=100&page=1',
                'https://github.com/ustcchy/Trio/releases/latest/download/Trio-update.json'])

    def test_release_attachment_cannot_redirect_or_skip_verification(self):
        valid = dict(repository=updater.REPO, version=NEXT, commit=SHA, truncated=False, tree=[{}])
        for change in (dict(repository='elsewhere'), dict(commit='../bad'), dict(version='beta'),
                       dict(truncated=True), dict(tree=[])):
            with patch.object(updater, 'download', side_effect=[
                    updater.GitHubUnavailable('rate limit'), json.dumps(dict(valid, **change))]):
                with self.assertRaises(ReleaseError):
                    updater.latest_tag()
        with patch.object(updater, 'download', return_value=b'invalid') as get:
            with self.assertRaises(ReleaseError):
                updater.latest_tag()
            self.assertEqual(get.call_count, 1)

    def test_selects_numeric_latest_even_on_second_page_and_ignores_preview(self):
        page = [tag('v50.9.10'), tag('v51.0-beta'), tag('v51.0.0-rc1'), tag('v50.099'),
                tag('v50.11/extra'), tag('HEAD')] + [tag(f'v1.{n}') for n in range(94)]
        replies = [json.dumps(page), json.dumps([tag('v'+NEXT)])]
        with patch.object(updater, 'download', side_effect=replies) as download:
            self.assertEqual(updater.latest_tag(), (NEXT, SHA))
        self.assertEqual(download.call_args.args[0],
                         'https://api.github.com/repos/ustcchy/Trio/tags?per_page=100&page=2')

    def test_malformed_github_responses_never_look_current(self):
        for data in [b'<html>', b'{}', b'[]', b'[{}]', json.dumps([tag('v9.0', '../url')]),
                     json.dumps([tag('v9.0'), tag('v9.0', 'b'*40)])]:
            with self.subTest(data=data), patch.object(updater, 'download', return_value=data):
                with self.assertRaises(ReleaseError):
                    updater.check()

    def test_older_or_equal_remote_does_not_download_notes_or_create_install_folder(self):
        for label in [releases.VERSION, '1.2']:
            with patch.object(updater, 'download', return_value=json.dumps([tag('v'+label)])) as get:
                self.assertEqual(updater.check()['state'], 'current')
                self.assertEqual(get.call_count, 1)
        self.assertFalse(self.dist.exists())

    def test_release_notes_use_exact_section_and_immutable_commit(self):
        body = '## 50.100 · other\n\n## 50.10 · 说明\n\n- 新内容\n\n## 50.9\nold'
        with patch.object(updater, 'download', return_value=body.encode()) as get:
            self.assertEqual(updater.release_notes(NEXT, SHA), '说明\n\n- 新内容')
            self.assertIn('/'+SHA+'/CHANGELOG.md', get.call_args.args[0])

    def test_github_failure_allows_verified_local_newer_release(self):
        with patch.object(updater, 'latest_tag', side_effect=ReleaseError('网络故障')) as get:
            with self.assertRaisesRegex(ReleaseError, '网络'):
                updater.check()
            with patch.object(releases, 'latest', return_value=NEXT):
                offer = updater.check()
                self.assertEqual(offer['version'], NEXT)
                self.assertEqual(offer['sha'], '')
                self.assertIn('网络故障', offer['notes'])
                updater.check(offline=True)
                self.assertEqual(get.call_count, 2)

    def test_preview_uses_separate_target_and_receipts(self):
        with patch.object(releases, 'PREVIEW', True):
            preview = releases.release_dir(self.root)
        self.assertEqual(preview, self.root / 'Applications/Trio Local')
        with patch.object(releases, 'DIST', preview):
            releases.build_target()
            self.assertFalse(self.dist.exists())

    def test_archive_only_writes_flat_resources_for_selected_commit(self):
        src = updater.unpack(archive(), self.root, NEXT, SHA)
        self.assertTrue((src / 'updater.py').exists())
        self.assertFalse((self.root / 'README.md').exists())

    def test_rejects_missing_resources_wrong_version_commit_paths_and_links(self):
        for raw in (archive(links=True), archive(version='1.0'), archive(comment='b'*40),
                    archive({'src/../escape': b'x'}), archive({'src/nested/file.py': b'x'}),
                    archive({'src/bundle.txt': b'desk.py\n'})):
            with tempfile.TemporaryDirectory(dir=self.root) as tmp, self.assertRaises(ReleaseError):
                updater.unpack(raw, Path(tmp), NEXT, SHA)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_checks_every_blob_even_if_the_archive_comment_is_correct(self):
        source = self.root / 'src'
        source.mkdir()
        path = source / 'desk.py'
        path.write_bytes(b'')
        tree = {'truncated': False, 'tree': [
            dict(path='src/desk.py', mode='100644', type='blob', sha='e69de29bb2d1d6434b8b29ae775ad8c2e48c5391')]}
        with patch.object(updater, 'download', return_value=json.dumps(tree)):
            updater.verify_sources(self.root, SHA)
            path.write_bytes(b'changed')
            with self.assertRaisesRegex(ReleaseError, '不一致'):
                updater.verify_sources(self.root, SHA)
            path.write_bytes(b'')
            (source / 'extra.py').touch()
            with self.assertRaisesRegex(ReleaseError, '不一致'):
                updater.verify_sources(self.root, SHA)

    def test_recheck_before_download_and_disk_guard(self):
        with patch.object(updater, 'latest_tag', return_value=(NEXT, 'b'*40)) as check, \
                patch.object(updater, 'download') as fetch, \
                patch.object(updater.shutil, 'disk_usage', return_value=Mock(free=0)):
            with self.assertRaisesRegex(ReleaseError, '空间'):
                updater.install(NEXT, SHA, lambda _: None)
            check.assert_not_called()
            with patch.object(updater, 'check_space'), self.assertRaisesRegex(ReleaseError, '变化'):
                updater.install(NEXT, SHA, lambda _: None)
            fetch.assert_not_called()

    def test_invalid_mac_download_preserves_old_release(self):
        old = releases.build_target()
        old.mkdir()
        for data in [b'broken',archive()]:
            spec = dict(size=len(data), sha256=hashlib.sha256(data).hexdigest())
            manifest = dict(version=NEXT, assets={updater.APP_ARCHIVES[0]:spec})
            with patch.object(updater, 'download', side_effect=[json.dumps(manifest),data]), \
                    patch.object(updater, 'latest_tag', return_value=(NEXT, SHA)), \
                    patch.object(releases, 'publish') as publish:
                with self.assertRaises(ReleaseError):
                    updater.install(NEXT, SHA, lambda _: None)
                publish.assert_not_called()
                self.assertEqual(list(self.dist.iterdir()), [old])

    def test_checks_binary_digest_version_and_edition_before_extracting(self):
        for preview in [True,False]:
            name=updater.APP_ARCHIVES[int(preview)]
            good=dict(size=4, sha256=hashlib.sha256(b'test').hexdigest())
            for key,version,spec in [(name,NEXT,dict(good,sha256='0'*64)),(name,'1.0',good),
                                    ('unknown',NEXT,good),(name,NEXT,dict(good,size=99*updater.MIB))]:
                manifest=dict(version=version,assets={key:spec})
                with patch.object(releases,'PREVIEW',preview), \
                        patch.object(updater,'download',side_effect=[json.dumps(manifest),b'test']) as get:
                    with self.assertRaises(ReleaseError):
                        updater.fetch_app(NEXT,SHA,lambda _:None)
                    self.assertIn(SHA,get.call_args_list[0][0][0])
                    if get.call_count > 1:
                        self.assertEqual(get.call_args[0][0],updater.ASSET_BASE+NEXT+'/'+name)

    def test_binary_rejects_links_absolute_and_parent_paths(self):
        for filename,kind in [('../escape',stat.S_IFREG),('/tmp/escape',stat.S_IFREG),
                              ('alias',stat.S_IFLNK),('dir\\escape',stat.S_IFREG)]:
            stream=io.BytesIO()
            with zipfile.ZipFile(stream,'w') as z:
                entry=zipfile.ZipInfo('Trio.app/Contents/'+filename)
                entry.external_attr=(kind|0o755)<<16
                z.writestr(entry,'bad')
            with tempfile.TemporaryDirectory(dir=self.root) as tmp, self.assertRaises(ReleaseError):
                updater.unpack_app(stream.getvalue(),Path(tmp),NEXT)

    def test_local_gemini_uses_verified_executable_or_reports_missing(self):
        import agents
        path=self.root/'agy'
        selected=self.root/'config/agy-path'
        with patch.object(agents,'AGY_PATH',selected),patch.object(agents,'_google_signed',return_value=False) as sign, \
                patch.object(agents,'_agy_paths',return_value=[path]):
            with self.assertRaises(FileNotFoundError):
                agents.agy_executable()
            path.write_text('fixture')
            path.chmod(0o700)
            with self.assertRaises(agents.DeskError):
                agents.select_agy(str(path))
            self.assertFalse(selected.exists())
            sign.return_value=True
            agents.select_agy(str(path))
            self.assertEqual(selected.read_text(),str(path))
            self.assertEqual(agents.agy_executable(),path)
            self.assertFalse(selected.stat().st_mode&0o077)

    def test_publish_preserves_existing_items_and_rolls_back_own_receipt_on_failure(self):
        target = releases.build_target(NEXT)
        target.mkdir()
        with patch.object(releases, '_fingerprint', return_value=b'a'*64):
            for failure in ['conflict', 'rename']:
                with tempfile.TemporaryDirectory(dir=self.dist) as tmp:
                    staging = Path(tmp)
                    releases.bundle(staging, NEXT).mkdir()
                    if failure == 'conflict':
                        with self.assertRaises(FileExistsError):
                            releases.publish(staging, NEXT)
                        self.assertTrue(target.is_dir())
                        target.rmdir()
                    else:
                        with patch.object(os, 'rename', side_effect=OSError()), self.assertRaises(OSError):
                            releases.publish(staging, NEXT)
                    self.assertFalse((self.dist / '.releases' / NEXT).exists())
            (self.dist / '.releases' / NEXT).write_bytes(b'existing')
            with tempfile.TemporaryDirectory(dir=self.dist) as tmp:
                staging = Path(tmp)
                releases.bundle(staging, NEXT).mkdir()
                with self.assertRaises(FileExistsError):
                    releases.publish(staging, NEXT)
                self.assertEqual((self.dist / '.releases' / NEXT).read_bytes(), b'existing')

    def test_single_flight_confirmation_and_no_web_selected_version(self):
        session = updater.Updater()
        gate = threading.Event()
        self.addCleanup(gate.set)

        def waiting(_):
            gate.wait(3)
            return dict(state='offer', version=NEXT, sha=SHA, notes='test')

        def finish():
            for _ in range(300):
                result = session.status()
                if result.get('state') not in ('checking', 'installing'):
                    return result
                time.sleep(.005)
            self.fail('worker timeout')

        with patch.object(updater, 'check', side_effect=waiting) as check, \
                patch.object(updater, 'install') as build, patch.object(releases, 'verified'):
            self.assertEqual(session.start()['state'], 'checking')
            self.assertEqual(session.start()['state'], 'checking')
            gate.set()
            offer = finish()
            self.assertEqual(check.call_count, 1)
            ticket = offer['ticket']
            with self.assertRaises(ReleaseError):
                session.confirmed(ticket)
            with self.assertRaises(ReleaseError):
                session.start('bad ticket')
            build.assert_not_called()
            session.start(ticket)
            self.assertEqual(finish()['state'], 'ready')
            self.assertEqual(session.confirmed(ticket), NEXT)
            self.assertEqual(build.call_args.args[:2], (NEXT, SHA))
            with self.assertRaises(ReleaseError):
                session.start(ticket)

    def test_check_failure_does_not_allow_restart(self):
        session = updater.Updater()
        with patch.object(updater, 'check', side_effect=ReleaseError('network failure')):
            session._work(None)
        self.assertIn('network', session.status()['error'])
        with self.assertRaises(ReleaseError):
            session.confirmed(None)


if __name__ == '__main__':
    unittest.main()
