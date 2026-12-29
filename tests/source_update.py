"""First install and upgrade from a simulated GitHub response. No launch, real accounts or network."""
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'
SHA = '3' * 40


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
            events.append((self.path,self.headers.get('Authorization')=='Bearer loopback-test','Authorization' in self.headers))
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
            assert events==[('/v1/models',False,False),('/v1/chat/completions','demo',[dict(role='user',content='完全模拟')])]
            path=Path.home()/'Library/Application Support/Trio/config.json'
            assert Path.home().name.startswith('trio-package-') and not path.exists()
            path.parent.mkdir(exist_ok=True,parents=True,mode=0o700)
            path.write_text(json.dumps({'apiKeys':{base:'loopback-test'}}))
            assert api_agents.request('custom',base,'demo')==dict(state='ready')
            assert events[-1]==('/v1/models',True,True)
            path.write_text('{bad')
            count=len(events)
            assert api_agents.request('custom',base,'demo')==dict(state='config')
            assert len(events)==count
            path.unlink()
        finally:
            local.shutdown()
            worker.join()
    print('PASS packaged API transport, loopback fixture only',flush=True)


def exercise(home):
    os.environ['HOME'] = str(home)
    sys.path.insert(0,str(ROOT/'tools'))
    from share import APP_ARCHIVES, OUTPUT, verify, VERSION
    import releases
    import updater
    manifest = verify()
    assert releases.DIST == home/'Applications/Trio'
    for local, name in enumerate(APP_ARCHIVES):
        identifier = 'local.tongzhuo.Desk'+('.Preview' if local else '')
        dist = home/'Applications'/('同桌试用' if local else 'Trio')
        data = (OUTPUT/name).read_bytes()
        def get(url, limit, *args):
            if '/tags?' in url:
                if '--limited-api' in sys.argv:
                    raise updater.GitHubUnavailable('rate limit')
                return json.dumps([dict(name='v'+VERSION,commit=dict(sha=SHA))])
            if url == updater.RELEASE_INDEX:
                return json.dumps(dict(repository=updater.REPO,version=VERSION,commit=SHA,truncated=False,tree=[{}]))
            if url == f'https://raw.githubusercontent.com/{updater.REPO}/{SHA}/tools/macos-release.json':
                return json.dumps(manifest)
            assert url == updater.ASSET_BASE+VERSION+'/'+name and len(data)==limit
            return data

        with patch.multiple(releases,DIST=dist,VERSION='4.2',CURRENT=home/'previous.app',
                            IDENTIFIER=identifier,PREVIEW=bool(local)),patch.object(updater,'download',side_effect=get):
            old = releases.build_target('4.2')
            old.mkdir()
            app = updater.install(VERSION,SHA,lambda _:None)
            assert app.name == f'Trio {VERSION}.app'
            assert releases.verified(dist,VERSION)==app and old.is_dir()
            try:
                updater.install(VERSION,SHA,lambda _:None)
            except releases.ReleaseError as e:
                assert '未覆盖' in str(e)
            else:
                raise AssertionError('Unexpected overwrite')
            assert not list(dist.glob('.update-*'))
        contents = app/'Contents'
        resources = contents/'Resources/app'
        python = contents/'Resources/python/bin/python3.12'
        assert not (contents/'Helpers/agy').exists() and not (contents/'Resources/agy.json').exists()
        for item in (SRC/'bundle.txt').read_text().splitlines():
            assert (SRC/item).read_bytes()==(resources/item).read_bytes()
        env = dict(HOME=str(home),PATH='/usr/bin:/bin',LANG='en_US.UTF-8')
        def run(*requests):
            result = subprocess.run([python,'-IBS',resources/'desk.py','desktop','--offline-stats'],
                 input=''.join(json.dumps(r)+'\n' for r in requests),capture_output=True,check=True,
                 cwd=home,env=env,text=True,timeout=15)
            return [json.loads(line) for line in result.stdout.splitlines()]
        sync = dict(action='sync')
        initial,created = run(sync,dict(action='seminar',op='create'))
        assert initial['appVersion']==VERSION and initial['preview']==bool(local) and not initial['rooms']
        resumed, = run(dict(sync,room=created['room']))
        assert resumed['seminar']['state']=='planning' and not resumed['turns']
        db = home/'Library/Application Support'/('Tongzhuo-Preview' if local else 'Tongzhuo')/'discussions.sqlite3'
        assert db.is_file()
        subprocess.run(['/usr/bin/codesign','--verify','--deep','--strict',app],check=True)
        print('PASS prebuilt update, signature, isolated first run and restart',name,flush=True)
        if not local:
            sys.path.insert(0,str(resources))
            check_transport(resources)
            sys.path.pop(0)


if __name__=='__main__':
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix='trio-package-') as tmp:
        exercise(Path(tmp).resolve())
