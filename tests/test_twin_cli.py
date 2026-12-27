"""Two actual Codex CLIs, one room, an empty home, and only a loopback model."""
import os,sys,json,time,tempfile,threading
from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
from pathlib import Path
from unittest.mock import patch
src=Path(__file__).resolve().parents[1]/'src'
sys.path.insert(0,str(src))
from turns import Runner
from store import Store
from desktop import dispatch
import unittest
from agents import CODEX

@unittest.skipUnless(CODEX.is_file(),'Requires the local Codex CLI')
class TwinCLI(unittest.TestCase):
    def test_b_can_respond_twice_while_a_handles_native_steer(self):
        events=[]
        gate,started=threading.Event(),threading.Event()
        class Responses(BaseHTTPRequestHandler):
            def log_message(self,*a):pass
            def do_POST(self):
                if self.path!='/v1/responses':return self.send_error(404)
                req=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                text=json.dumps(req['input'],ensure_ascii=False)
                who='A' if '你是 Codex A' in text else 'B' if '你是 Codex B' in text else 'unknown'
                assert who!='unknown' and not ('你是 Codex A' in text and '你是 Codex B' in text)
                tag='with_update' if 'fx_update' in text else 'original'
                events.append((who,tag))
                n=str(len(events))
                if who=='A' and tag=='original':
                    started.set()
                    gate.wait(21)
                item=dict(type='message',id='msg_'+n,role='assistant',phase='final_answer',content=[dict(type='output_text',text='fixture '+who+' '+tag)])
                self.send_response(200)
                self.send_header('Content-Type','text/event-stream')
                self.end_headers()
                for event in (dict(type='response.created',response=dict(id='resp_'+n)),dict(type='response.output_item.done',item=item),
                              dict(type='response.completed',response=dict(id='resp_'+n,status='completed',usage=dict(input_tokens=30,output_tokens=5,total_tokens=35)))):
                    self.wfile.write(('data: '+json.dumps(event)+'\n\n').encode())
                    self.wfile.flush()
        with tempfile.TemporaryDirectory(prefix='deskmate-twin-test-') as root,ThreadingHTTPServer(('127.0.0.1',0),Responses) as api:
            threading.Thread(target=api.serve_forever,daemon=True).start()
            st=Store(Path(root)/'Desk')
            home=st.root/'Codex'
            home.mkdir(mode=0o700)
            (home/'config.toml').write_text(f'''model_provider = "fixture"
        cli_auth_credentials_store = "file"
        [model_providers.fixture]
        name = "fixture"
        base_url = "http://127.0.0.1:{api.server_port}/v1"
        wire_api = "responses"
        requires_openai_auth = false
        supports_websockets = false
        request_max_retries = 0
        stream_max_retries = 0
        ''')
            env=dict(PATH='/usr/bin:/bin',HOME=root,LANG='en_US.UTF-8',NO_PROXY='localhost,127.0.0.1')
            profiles={w:dict(model='gpt-6.3-astra',provider='codex',effort='low') for w in ['codex','gemini']}
            a=b=st.create('fixture twins',profiles=profiles,policy=dict(mode='room'),peer_mode='off',pure_mode=True)[0]
            st.control(a,'permissions',dict(search=False,commands=False))
            with patch('clients.client_env',return_value=env),patch('clients.TIMEOUT',28),patch('clients.system_proxy',lambda:{}):
                runner=Runner(st,read_quota=lambda who:[])
                def send(rid,body):
                    dispatch(st,dict(room=rid,action='send',body=body),runner)
                def wait_for(rid,condition,timeout=9):
                    end=time.monotonic()+timeout
                    while time.monotonic()<end:
                        data=st.snapshot(rid)
                        if condition(data['turns']):return data
                        if any(t['state']=='failed' for t in data['turns']):break
                        time.sleep(.035)
                    raise RuntimeError([(t['state'],t['stage'],t['error']) for t in data['turns']])
                try:
                    send(a,'@all fx_same_room')
                    assert started.wait(9),events


                    wait_for(b,lambda t:t[-1]['state']=='done')
                    bpid=runner.clients.sessions[b,'gemini','group'].host.proc.pid
                    send(b,'@b fx_second')
                    d=wait_for(b,lambda t:t[-1]['state']=='done')
                    assert bpid==runner.clients.sessions[b,'gemini','group'].host.proc.pid
                    assert len(d['turns'])==3 and d['turns'][-1]['attempts'][0]['metrics']['reused']
                    assert st.snapshot(a)['turns'][0]['state']=='running'

                    send(a,'@a fx_update')
                    wait_for(a,lambda t:t[0].get('mentions',[{}])[0].get('delivery')=='steer')

                    gate.set()
                    data=wait_for(a,lambda t:t[0]['state']=='done')
                    apid=runner.clients.sessions[a,'codex','group'].host.proc.pid

                    assert apid!=bpid and len(data['turns'])==3 and len(data['turns'][0]['attempts'])==1
                    assert ('B','with_update') not in events
                    assert runner.clients.sessions[a,'codex','group'].native!=runner.clients.sessions[b,'gemini','group'].native
                    assert ('A','with_update') in events and 'with_update' in data['messages'][-1]['body']
                finally:
                    gate.set()
                    runner.close()
                    api.shutdown()
