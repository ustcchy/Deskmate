"""First install and upgrade from a simulated GitHub response. No launch, real accounts or network."""
import hashlib
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import runpy
import tempfile
import time
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'
SHA = '3' * 40


def snapshot(version):
    data = io.BytesIO()
    files = ['src/' + f for f in (SRC / 'bundle.txt').read_text().splitlines()]
    files += ['src/main.swift', 'src/DeepSeek.swift', 'tools/mac.json']
    prefix = 'Deskmate-' + SHA + '/'
    with zipfile.ZipFile(data, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        archive.comment = SHA.encode()
        for name in files:
            archive.write(ROOT / name, prefix + name)
        info = plistlib.loads((SRC / 'Info.plist').read_bytes())
        info.update(CFBundleShortVersionString=version, DeskProductVersion=version,
                    CFBundleVersion=str(int(info['CFBundleVersion']) + 1))
        archive.writestr(prefix + 'src/Info.plist', plistlib.dumps(info))
        # Executing a downloaded icon generator, Makefile or installer is an error.
        archive.writestr(prefix + 'src/icon.swift', b'#error("unexpected local execution")')
        archive.writestr(prefix + 'Makefile', b'all:\n\tfalse\n')
    return data.getvalue()


def check_transport(resources):
    """Use the packaged native worker with a loopback-only OpenAI-compatible fixture."""
    events=[]
    class Local(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass
        def reply(self,data):
            encoded=json.dumps(data).encode()
            self.send_response(200)
            self.send_header('Content-Type','application/json')
            self.send_header('Content-Length',str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)
        def do_GET(self):
            events.append((self.path,'Authorization' in self.headers))
            self.reply(dict(data=[dict(id='demo')]))
        def do_POST(self):
            payload=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            events.append((self.path,payload['model'],payload['messages']))
            self.reply(dict(choices=[dict(finish_reason='stop',message=dict(content='本机确认',reasoning_content='private'))],
                            usage=dict(prompt_tokens=5,completion_tokens=3,total_tokens=8)))
    with HTTPServer(('127.0.0.1',0),Local) as local:
        worker=threading.Thread(target=local.serve_forever,daemon=True)
        worker.start()
        try:
            import api_agents
            assert Path(api_agents.__file__).parent==resources
            base=f'http://127.0.0.1:{local.server_port}/v1'
            assert api_agents.request('custom',base,'demo')==dict(state='ready')
            answer=api_agents.request('custom',base,'demo','完全模拟')
            assert answer['text']=='本机确认' and answer['usage']['total_tokens']==8 and 'private' not in str(answer)
            assert events==[('/v1/models',False),('/v1/chat/completions','demo',[dict(role='user',content='完全模拟')])]
        finally:
            local.shutdown()
            worker.join()
    print('PASS packaged API transport, loopback fixture only',flush=True)


def exercise(home):
    os.environ['HOME'] = str(home)
    sys.path.insert(0, str(ROOT / 'tools'))
    from share import pack
    zip_path = pack(home)
    with zipfile.ZipFile(zip_path) as z:
        assert z.testzip() is None
        entry = z.getinfo(zip_path.stem + '/安装 Trio.command')
        assert (entry.external_attr >> 16) & 0o111
        assert all(p.startswith(zip_path.stem + '/') for p in z.namelist())
        z.extractall(home)
    kit = home / zip_path.stem
    sys.path[0] = str(kit / 'src')
    import releases
    import updater
    if not (ROOT / '.runtime/agy').is_file():
        raise SystemExit('请先用 make prepare 准备构建依赖。')
    assert releases.DIST == home / 'Applications/Trio'
    assert releases.HERE == kit / 'src'

    def local_cli(manifest, target, env):
        assert manifest.resolve() == kit / 'tools/mac.json'
        assert manifest.read_bytes() == (ROOT / 'tools/mac.json').read_bytes()
        subprocess.run(['/bin/cp', '-c', ROOT / '.runtime/agy', target], check=True)

    # Use the real signed binary in lieu of the 300 MB client download. Never open a real app.
    with patch.object(updater.official, 'fetch', side_effect=local_cli) as fetch, \
            patch.object(releases, 'launch') as launch:
        runpy.run_path(str(kit / 'tools/install.py'), run_name='__main__')
        launch.assert_called_once()
        fetch.assert_called_once()
        app = launch.call_args.args[0]
        assert updater.first_install(print) == app
        fetch.assert_called_once()
    assert releases.verified(releases.DIST, releases.VERSION) == app
    assert not list(releases.DIST.glob('.install-*'))
    print('PASS first installation and idempotent reopen in temporary home', flush=True)
    resources = app / 'Contents/Resources/app'
    # Run the packaged modules without a source tree in the import path.
    sys.path[:2] = [str(resources)]
    for mod in ('releases', 'updater', 'official'):
        del sys.modules[mod]
    import releases
    import updater
    assert releases.CURRENT == app
    check_transport(resources)
    version = '.'.join(map(str, (*releases.version_key(releases.VERSION)[:2],
                                  releases.version_key(releases.VERSION)[2]+1)))
    archive = snapshot(version)
    tree = []
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        for name in z.namelist():
            body = z.read(name)
            blob = b'blob %d\0' % len(body) + body
            tree.append(dict(path=name.split('/', 1)[1], sha=hashlib.sha1(blob).hexdigest(),
                             type='blob', mode='100644'))
    limited = '--limited-api' in sys.argv
    urls = []

    def fixture(url, *_):
        urls.append(url)
        if limited and url.startswith('https://api.github.com/'):
            raise updater.GitHubUnavailable('模拟 GitHub 查询限流')
        if limited and url == updater.RELEASE_INDEX:
            return json.dumps(dict(repository=updater.REPO, version=version, commit=SHA,
                                   tree=tree, truncated=False)).encode()
        if url.startswith('https://api.github.com/repos/ustcchy/Deskmate/tags?'):
            return json.dumps([dict(name='v'+version, commit=dict(sha=SHA))]).encode()
        if url == f'https://raw.githubusercontent.com/ustcchy/Deskmate/{SHA}/CHANGELOG.md':
            return ('## ' + version + ' · 模拟更新\n\n- 测试内容').encode()
        if url == f'https://api.github.com/repos/ustcchy/Deskmate/git/trees/{SHA}?recursive=1':
            return json.dumps(dict(truncated=False, tree=tree)).encode()
        assert url == f'https://codeload.github.com/ustcchy/Deskmate/zip/{SHA}'
        return archive

    def finish():
        previous = None
        deadline = time.monotonic() + 680
        while time.monotonic() < deadline:
            state = session.status()
            if previous != state:
                print(state.get('message', state.get('state')), flush=True)
                previous = state
            assert 'error' not in state, state
            if state['state'] in ('offer', 'ready'):
                return state
            time.sleep(.1)
        raise AssertionError('timeout')

    def desktop(bundle, *requests):
        env = dict(HOME=str(home), PATH='/usr/bin:/bin', LANG='en_US.UTF-8')
        result = subprocess.run([sys.executable, '-IB', bundle / 'Contents/Resources/app/desk.py',
                                 'desktop', '--offline-stats'], cwd=home, env=env, capture_output=True,
                                input=''.join(json.dumps(r)+'\n' for r in requests), text=True,
                                timeout=30, check=True)
        replies = [json.loads(line) for line in result.stdout.splitlines()]
        assert len(replies) == len(requests) and not any('error' in r for r in replies)
        return replies

    first, = desktop(app, dict(action='seminar', op='create'))
    with patch.object(updater, 'download', fixture), patch.object(
            updater.official, 'fetch', side_effect=AssertionError('unexpected download')):
        session = updater.Updater()
        session.start()
        offer = finish()
        assert offer['version'] == version and '测试内容' in offer['notes']
        assert len(urls) == (3 if limited else 2) and not releases.bundle(releases.DIST, version).exists()
        session.start(offer['ticket'])
        assert finish()['state'] == 'ready'
        assert session.confirmed(offer['ticket']) == version and len(urls) == (8 if limited else 5)
        if limited:
            assert urls.count(updater.RELEASE_INDEX) == 3
            print('PASS GitHub release index used for check, recheck and source verification')
    new = releases.verified(releases.DIST, version)
    assert not list(releases.DIST.glob('.update-*'))
    assert releases.verified(releases.DIST, releases.VERSION) == app
    after, = desktop(new, dict(action='sync', room=first['room']))
    assert after['appVersion'] == version and after['seminarPreferences']['seminar'] == first['room']
    assert after['seminar']['state'] == 'planning' and not after['turns']
    print('PASS packaged updater, confirmed archive, signed build, preserved original and seminar, no temp files')


if __name__ == '__main__':
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix='desk-source-') as directory:
        try:
            exercise(Path(directory).resolve())
        except Exception as exc:
            if isinstance(exc.__cause__, subprocess.CalledProcessError):
                print(exc.__cause__.stderr.decode(errors='replace')[:1800])
            raise
