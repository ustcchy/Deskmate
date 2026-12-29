"""No real accounts. Test the Windows worker protocol and local-only boundaries on either host."""
from contextlib import contextmanager
import hashlib
import io
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path, PureWindowsPath
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'src'))
sys.path.insert(0, str(ROOT/'tools'))

import api_agents
import desktop
import store
import windows_api as api
import windows_runtime as runtime
import windows as packaging
from store import DeskError


@contextmanager
def mock_service():
    requests = []
    class MockAPI(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            requests.append((self.path, self.headers.get('Authorization'), None))
            if self.path.startswith('/redirect/'):
                self.send_response(302)
                self.send_header('Location', '/private')
                self.end_headers()
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"data":[{"id":"demo"}]}')

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            requests.append((self.path, self.headers.get('Authorization'), body))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(dict(choices=[dict(message=dict(content='完成核对', reasoning='hidden'),
                                                          finish_reason='stop')],
                                             usage=dict(total_tokens=17, hidden=982))).encode())

    server = ThreadingHTTPServer(('127.0.0.1', 0), MockAPI)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield 'http://127.0.0.1:'+str(server.server_port), requests
    finally:
        server.shutdown()
        server.server_close()
        worker.join()


class WindowsPort(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        env = patch.dict(os.environ, LOCALAPPDATA=str(self.home))
        env.start()
        self.addCleanup(env.stop)

    def test_windows_pipe_uses_local_profile_and_reopens_seminar(self):
        # Keep pathlib and the underlying OS real. Switch only the two code paths
        # that a Windows backend takes for file policy and desktop dispatch.
        class Windows:
            name = 'nt'
            def __getattr__(self, key):
                return getattr(os, key)

        def send(*messages):
            data = b''.join(json.dumps(m,ensure_ascii=False).encode()+b'\n' for m in messages)
            stdin, stdout = io.BytesIO(data), io.BytesIO()
            with patch.object(desktop,'os', Windows()), patch.object(store,'os', Windows()), \
                 patch.object(store,'windows_runtime',runtime,create=True), \
                 patch.object(desktop,'sys', SimpleNamespace(stdin=SimpleNamespace(buffer=stdin),
                                                           stdout=SimpleNamespace(buffer=stdout))):
                desk = store.Store(runtime.data_dir())
                desktop.serve(desk,None,desktop.catalog(),offline=True)
            return [json.loads(line) for line in stdout.getvalue().splitlines()]

        with patch.object(Path,'home',return_value=self.home), patch.object(desktop.updater,'Updater') as mac:
            start, created = send(dict(action='sync'),dict(action='seminar',op='create'))
            self.assertTrue(start['seminarOnly'])
            self.assertEqual(start['appVersion'],packaging.VERSION)
            room = created['room']
            renamed, status, refused = send(dict(action='rename',room=room,value='研讨记录 🐧'),
                dict(action='windows-key',op='status',provider='custom',base='https://trio.invalid/v1'),
                dict(action='update_check',drafts=False))
            self.assertTrue(renamed['ok'])
            self.assertEqual(status['status'],'missing')
            self.assertIn('Windows',refused['error'])
            snapshot, = send(dict(action='sync',room=room,known=0))
            self.assertIsInstance(snapshot['seminar'],dict)
            self.assertEqual(snapshot['rooms'][0]['title'],'研讨记录 🐧')
            self.assertTrue((self.home/'Trio/discussions.sqlite3').is_file())
            mac.assert_not_called()

    def test_isolated_subprocess_for_completion_and_model_check(self):
        with mock_service() as (base, calls), patch.object(api_agents, 'WINDOWS', True):
            self.assertEqual(api_agents.request('custom',base+'/v1','demo'), {'state':'ready'})
            self.assertEqual(api_agents.request('custom',base+'/v1','missing'), {'state':'model'})
            self.assertEqual(api_agents.request('custom',base+'/redirect','demo'), {'state':'redirect'})
            self.assertEqual(api_agents.request('custom',base+'/v1/chat/completions/','demo','问题一\n问题二'),
                             dict(state='ready',text='完成核对',usage={'total_tokens':17}))
            self.assertEqual(len(calls),4)
            self.assertEqual(calls[0],('/v1/models',None,None))
            self.assertEqual(calls[-1],('/v1/chat/completions',None,dict(model='demo',stream=False,
                               messages=[dict(role='user',content='问题一\n问题二')])))
            self.assertFalse(any('/private' in path for path, _, _ in calls))

    def test_cancel_before_worker_reads_prompt(self):
        signal = threading.Event()
        signal.set()
        with patch.object(api_agents,'WINDOWS',True):
            with self.assertRaisesRegex(DeskError,'停止'):
                api_agents.request('custom','http://localhost:1','demo','不应发出',signal)

    def test_invalid_endpoints_never_read_key(self):
        with patch.object(api, 'read_key') as read:
            for url in ['http://example.org', 'https://user:pass@example.org', 'https://x.org:0/v1',
                        'https://x.org/a/../b', 'http://localhost.example.org', 'https://x.org/?key=1']:
                with self.assertRaises(DeskError):
                    api.request(dict(provider='custom',base=url,model='demo'))
            read.assert_not_called()
        with patch.object(api, 'read_key', return_value=None):
            self.assertEqual(api.request(dict(provider='deepseek',base='https://example.org',model='demo')),
                             dict(state='key'))

    def test_key_actions_are_provider_and_address_scoped(self):
        # Only substitute the OS primitive here. Trio.exe --self-test runs the real DPAPI.
        vault = {}
        def protect(value, entropy, decrypt=False):
            if decrypt:
                if vault.get(entropy, (None,))[0] != value:
                    raise ValueError
                return vault[entropy][1]
            tag = os.urandom(32)
            vault[entropy] = (tag, value)
            return tag
        with patch.object(api, 'protect', side_effect=protect):
            def action(op, base, **extra):
                out = api.key_action(dict(provider='custom', op=op, base=base, **extra))
                self.assertNotIn('fake-credential',str(out))
                return out['status']
            with mock_service() as (host, calls):
                one, two = host+'/v1', host+'/v2'
                self.assertEqual(action('set',one,key='two lines\n'), 'invalid')
                self.assertEqual(action('set',one,key='fake-credential'), 'saved')
                self.assertEqual(action('status',one+'/chat/completions/'), 'saved')
                self.assertEqual(action('status',two), 'missing')
                api.request(dict(provider='custom',base=one,model='demo'))
                api.request(dict(provider='custom',base=two,model='demo'))
                self.assertEqual([r[1] for r in calls],['Bearer fake-credential',None])
                [blob] = (self.home/'Trio/Keys').glob('*.dpapi')
                self.assertNotIn(b'fake-credential',blob.read_bytes())
                self.assertEqual(action('remove',one),'removed')
                self.assertEqual(action('status',one),'missing')
                blob.write_bytes(b'broken')
                self.assertEqual(action('set',one,key='replacement'),'failed')
                self.assertEqual(blob.read_bytes(),b'broken')
            self.assertNotEqual(api.service(dict(provider='deepseek'))[1],
                                api.service(dict(provider='custom',base=api_agents.DEEPSEEK))[1])

    def test_partial_replies_and_raw_errors_never_become_posts(self):
        for status, expected in [(401,'login'),(403,'login'),(429,'busy'),(400,'model'),
                                 (404,'model'),(402,'balance'),(307,'redirect'),(500,'network')]:
            self.assertEqual(api.parse(status,b'private','demo',False),dict(state=expected))
        for raw in [b'{}',b'invalid',b'{"choices":[{"finish_reason":"length","message":{"content":"draft"}}]}']:
            self.assertEqual(api.parse(200,raw,'demo',False),dict(state='partial'))
        self.assertEqual(api.parse(200,b'x'*(api.LIMIT+1),'demo',False),dict(state='unknown'))

    def test_links_and_windows_aliases_are_rejected(self):
        folder = self.home/'memories'
        folder.mkdir()
        doc = folder/'example.md'
        doc.write_bytes(b'sample')
        with runtime.read_document(self.home,['memories','example.md']) as src:
            self.assertEqual(src.read(),b'sample')
        for leaf in ('..','x:y','notes\\name','c:\\name','file.','file ','a/b'):
            with self.assertRaises(OSError):
                runtime.read_document(self.home,[leaf])
        self.assertTrue(runtime.linked(SimpleNamespace(st_mode=0,st_file_attributes=1024)))
        os.link(doc,folder/'second.md')
        with self.assertRaises(OSError):
            runtime.read_document(folder,['example.md'])
        if os.name != 'nt':
            (self.home/'alias').symlink_to(folder)
            with self.assertRaises(OSError):
                runtime.check_path(self.home/'alias/private')
            self.assertNotIn('alias',next(runtime.walk(self.home))[1])

    def test_cli_selection_never_runs_shell_shims(self):
        for path in ('codex.exe',r'C:\Users\Public\codex.cmd',r'\\host\external\codex.exe',
                     r'C:\test\other.exe',r'C:\local\codex.ps1'):
            self.assertFalse(runtime.approved(PureWindowsPath(path),'codex'))
        with self.assertRaises(DeskError):
            runtime.select('gemini',str(self.home/'agy.exe'),'a'*64)
        binary = self.home/'codex.exe'
        binary.write_bytes(b'demo')
        digest = hashlib.sha256(binary.read_bytes()).hexdigest()
        self.assertTrue(runtime._trusted(binary,'codex',digest,(1,2,3,4)))
        binary.write_bytes(b'different')
        self.assertFalse(runtime._trusted(binary,'codex',digest,(1,2,4,9)))
        with patch.object(runtime, 'signature', return_value=False) as verify:
            self.assertFalse(runtime._trusted(binary,'gemini',digest,(1,2,3,4)))
            verify.assert_called_once()

    def test_npm_layout_and_picker_hint_never_start_the_binary(self):
        cli = self.home / ('npm/node_modules/@openai/codex/node_modules/@openai/'
                           'codex-win32-x64/vendor/x86_64-pc-windows-msvc/bin/codex.exe')
        cli.parent.mkdir(parents=True)
        cli.write_bytes(b'test')
        with patch.dict(os.environ,APPDATA=str(self.home),PATH=''),patch.object(Path,'home',return_value=self.home):
            with patch.object(runtime,'signature') as signature:
                self.assertEqual(runtime.picker_hint('codex'),str(cli))
                signature.assert_not_called()
            with patch.object(runtime,'approved',return_value=False):
                with self.assertRaises(FileNotFoundError):
                    runtime.executable('codex')

    def test_client_environment_and_proxies(self):
        with patch.dict(os.environ, SYSTEMROOT=str(self.home), CODEX_HOME='other', OPENAI_API_KEY='private'):
            env=runtime.environment()
            self.assertNotIn('OPENAI_API_KEY',env)
            self.assertNotIn('CODEX_HOME',env)
            self.assertIn('SYSTEMROOT',env)
        self.assertEqual(runtime.loopback_proxies(dict(http='http://127.0.0.1:3128',
                         https='http://[::1]:8080')),dict(HTTP_PROXY='http://127.0.0.1:3128',
                                                         HTTPS_PROXY='http://[::1]:8080'))
        for value in ('http://example.com:3128','http://key@localhost:1000','http://localhost:99999',
                      'http://localhost:80/private','socks5://localhost:8080'):
            self.assertFalse(runtime.loopback_proxies({'https':value}))

    def test_stale_packages_are_not_release_candidates(self):
        archive = self.home/packaging.NAME
        archive.write_bytes(b'temporary test file')
        checksum = packaging.digest(archive)
        metadata = dict(version=packaging.VERSION,inputs=packaging.inputs(),
                        size=archive.stat().st_size,sha256=checksum)
        (self.home/'windows-release.json').write_text(json.dumps(metadata))
        self.assertEqual(packaging.release(self.home,packaging.VERSION),(archive,checksum))
        with self.assertRaises(ValueError):
            packaging.release(self.home,'0.1')
        with patch.object(packaging,'inputs',return_value='changed'):
            with self.assertRaises(ValueError):
                packaging.release(self.home,packaging.VERSION)
        archive.write_bytes(b'changed test file')
        with self.assertRaises(ValueError):
            packaging.release(self.home,packaging.VERSION)

    def test_package_inputs_have_no_personal_state_or_mac_launcher(self):
        files = dict(packaging.resources())
        self.assertTrue({'app/desk.py','app/windows_api.py','app/windows_runtime.py','app/Info.plist',
                         'app/web/app.js','app/web/index.html'} <= set(files))
        for name in files:
            self.assertNotRegex(name,r'(?i)\.(db|sqlite3|dpapi|swift|zsh|pem|key|json|pyc)$')
        self.assertNotIn('app/setup_local.py',files)
        with self.assertRaises((ValueError,FileExistsError)):
            packaging.build(self.home)
        with self.assertRaises(ValueError):
            packaging.check_pe(b'X'*100)
