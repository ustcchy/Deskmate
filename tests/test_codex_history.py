"""Synthetic Codex desktop indexes, scoped dynamic tools and upgrade behaviour."""
from http.server import BaseHTTPRequestHandler,HTTPServer
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import queue
import threading
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import agents
import clients
import codex_history as history
from desktop import dispatch
from store import DeskError,Store,history_scope


def uid(n):
    return str(uuid.UUID(int=n))


def sample(home):
    home.mkdir()
    def assignment(key):
        return dict(projectKind='local',projectId=key)
    settings={'local-projects':{k:dict(id=k,name='Project '+k.upper(),rootPaths=['/projects/'+k])
                               for k in ('a','b')},
              'thread-project-assignments':{uid(1):assignment('a'),uid(2):assignment('b'),
                uid(6):dict(projectKind='chatgpt',projectId='a'),uid(7):assignment('a')},
              'thread-project-membership-host-ids':{uid(7):'remote'},
              'projectless-thread-ids':[uid(4)],
              'app-server-project-id-by-legacy-project-id-by-host':{'local:demo':{'a':'server-a'}}}
    with sqlite3.connect(home/'.codex-global-state.sqlite') as db:
        db.execute('CREATE TABLE settings(scope,key,value)')
        db.executemany("INSERT INTO settings VALUES('global',?,?)",[(k,json.dumps(v)) for k,v in settings.items()])
    with sqlite3.connect(home/'state_5.sqlite') as db:
        db.execute('''CREATE TABLE threads(id,cwd,project_id,name,title,updated_at,archived,source,thread_source)''')
        def add(n,name='Out of scope',folder='a',pid=None,archived=0,source='vscode',kind='user'):
            db.execute('INSERT INTO threads VALUES(?,?,?,?,?,?,?,?,?)',
                (uid(n),'/projects/'+folder,pid,name,'Private prompt',100-n,archived,source,kind))
        add(1,'讨论 - 4','b')
        add(2)
        add(3,'Fallback')
        add(4)
        add(5,'Archived',archived=1)
        add(6)
        add(7)
        add(8,'By server ID','b','server-a')
        add(9,source='exec')
        add(10,kind='subagent')
        add(11,pid='unrecognized')
        add(12,folder='a-unrelated')
    with sqlite3.connect(home/'thread_history_1.sqlite') as db:
        db.execute('CREATE TABLE thread_items(thread_id,rollout_ordinal,item_type,item_json)')
        def user(text):
            return dict(type='userMessage',content=[dict(type='text',text=text),dict(type='image',url='SECRET_IMG')])
        def answer(text,phase='final_answer'):
            return dict(type='agentMessage',text=text,phase=phase)
        items=[user('# AGENTS.md instructions\nSECRET_CONTEXT'),user('讨论正文'),
               answer('SECRET_NOTE','commentary'),dict(type='reasoning',text='SECRET_REASON'),
               dict(type='commandExecution',output='SECRET_LOG'),answer('实验结果 alpha'),
               user('API_KEY=SECRET_CREDENTIAL_123456'),user('# Files mentioned by the user:\nSECRET_PATH\n## My request:\n再问'),
               answer('结论 beta\n<oai-mem-citation>SECRET_META</oai-mem-citation>'),
               dict(type='mcpToolCall',text='SECRET_TOOL')]
        db.executemany('INSERT INTO thread_items VALUES(?,?,?,?)',
                       [(uid(1),n,v['type'],json.dumps(v)) for n,v in enumerate(items)])
        for n in range(2,13):
            db.execute('INSERT INTO thread_items VALUES(?,?,?,?)',
                       (uid(n),0,'agentMessage',json.dumps(answer('allowed' if n in (3,5,8) else 'SECRET_OTHER'))))
    return settings


class History(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve()
        self.home=self.root/'.codex'
        self.settings=sample(self.home)
        for p in [patch('recall.APP_HOME',self.home),patch('clients.system_proxy',return_value={}),
                  patch('agents.system_proxy',return_value={})]:
            p.start()
            self.addCleanup(p.stop)
        self.scope=history_scope(['a'])
        self.st=Store(self.root/'Desk')
        self.profiles={w:dict(model=w,effort='low') for w in ('gemini','codex')}
        self.models={w:[dict(model=w,name=w,levels=['low'])] for w in self.profiles}
        self.room=self.st.create('示例',profiles=self.profiles,peer_mode='off',policy={'mode':'room'})[0]

    def call(self,action,**kwargs):
        return dispatch(self.st,dict(action=action,room=self.room,**kwargs),models=self.models)

    def update(self,key):
        with sqlite3.connect(self.home/'.codex-global-state.sqlite') as db:
            db.execute('UPDATE settings SET value=? WHERE key=?',(json.dumps(self.settings[key]),key))

    def find(self,action,**args):
        return history.lookup(self.scope,dict(action=action,**args))

    def test_sidebar_and_scope_exclude_other_projects_remote_and_non_user_threads(self):
        self.assertEqual([p['id'] for p in self.call('codex_projects')['projects']],['a','b'])
        self.assertEqual(self.find('projects')['projects'],[dict(id='a',name='Project A')])
        self.assertEqual([t['title'] for t in self.find('threads')['threads']],['讨论 - 4','Fallback','By server ID'])
        titles=self.find('threads',project='project a',query='讨论－4')['threads']
        self.assertEqual(titles[0]['threadId'],uid(1))
        self.assertNotIn('Private prompt',str(titles))
        self.assertNotIn('/projects',str(titles))
        self.assertEqual(len(self.find('threads',includeArchived=True)['threads']),4)
        for n in (2,4,5,6,7,9,10,11,12):
            with self.subTest(n=n),self.assertRaises(DeskError):
                self.find('read',threadId=uid(n))
        with self.assertRaises(DeskError):self.find('threads',project='Project B')
        with self.assertRaises(DeskError):self.find('search',threadId=uid(2),query='SECRET')
        with self.assertRaises(DeskError):self.find('read',threadId=uid(1),cursor=uid(2)+':0:0')
        self.assertEqual(self.find('search',query='SECRET')['matches'],[])
        self.assertEqual(len(history.lookup('all',{'action':'threads'})['threads']),4)
        self.assertIn('allowed',str(self.find('read',threadId=uid(5),includeArchived=True)))

    def test_only_visible_qa_search_and_read_do_not_write_source(self):
        before={p:p.read_bytes() for p in self.home.iterdir()}
        data=self.find('read',threadId=uid(1))
        self.assertNotIn('SECRET',str(data))
        self.assertEqual([m['body'] for m in data['messages']],
                         ['讨论正文','实验结果 alpha','［已略去含疑似凭据的消息］','再问','结论 beta'])
        self.assertEqual([m['sender'] for m in data['messages']],['user','codex','user','user','codex'])
        hit=self.find('search',project='a',query='ALPHA')['matches'][0]
        self.assertEqual(hit['snippet'],'实验结果 alpha')
        self.assertIn('实验结果 alpha',str(self.find('read',threadId=hit['threadId'],cursor=hit['readCursor'])))
        question=self.find('search',query='讨论正文')['matches'][0]
        pair=self.find('read',threadId=question['threadId'],cursor=question['readCursor'])
        self.assertEqual([m['body'] for m in pair['messages']],['讨论正文','实验结果 alpha'])
        self.assertEqual(before,{p:p.read_bytes() for p in self.home.iterdir()})

    def test_fresh_membership_and_unique_exact_root(self):
        self.assertIn('讨论正文',str(self.find('read',threadId=uid(1))))
        self.settings['thread-project-assignments'][uid(1)]['projectId']='b'
        self.update('thread-project-assignments')
        with self.assertRaises(DeskError):self.find('read',threadId=uid(1))
        self.settings['local-projects']['b']['rootPaths'].append('/projects/a')
        self.update('local-projects')
        with self.assertRaises(DeskError):self.find('read',threadId=uid(3))
        self.settings['local-projects']['b']['name']='Project A'
        self.update('local-projects')
        with self.assertRaises(DeskError):
            history.lookup('all',dict(action='threads',project='Project A'))

    def test_paging_preserves_characters_and_continuation_when_new_answers_arrive(self):
        original=self.find('read',threadId=uid(1))
        result=[]
        with patch.object(history,'PAGE_CHARS',4):
            cursor=''
            for n in range(100):
                data=self.find('read',threadId=uid(1),cursor=cursor)
                if n==0:
                    with sqlite3.connect(self.home/'thread_history_1.sqlite') as db:
                        db.execute("INSERT INTO thread_items VALUES(?,100,'agentMessage',?)",
                                   (uid(1),json.dumps(dict(type='agentMessage',text='新消息'))))
                result[0:0]=[m['body'] for m in data['messages']]
                cursor=data['nextCursor']
                if cursor is None:
                    break
            self.assertIsNone(cursor)
        self.assertEqual(''.join(result),''.join(m['body'] for m in original['messages']))
        self.assertIn('新消息',str(self.find('read',threadId=uid(1))))
        with patch.object(history,'LIST_LIMIT',1),patch.object(history,'SCAN_LIMIT',1):
            first=self.find('threads')
            self.assertEqual(self.find('threads',cursor=first['nextCursor'])['threads'][0]['threadId'],uid(3))
            cursor=''
            found=[]
            for _ in range(30):
                page=self.find('search',query='allowed',cursor=cursor)
                found.extend(hit['threadId'] for hit in page['matches'])
                cursor=page['nextCursor']
                if cursor is None:break
            self.assertEqual(found,[uid(3),uid(8)])
            self.assertIsNone(cursor)

    def test_live_wal_and_bad_inputs_are_safe(self):
        with sqlite3.connect(self.home/'state_5.sqlite') as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute("UPDATE threads SET name='new title' WHERE id=?",(uid(1),))
            db.commit()
            self.assertEqual(self.find('threads',query='NEW')['threads'][0]['title'],'new title')
        for bad in (dict(action='read',threadId='../../secret'),dict(action='search'),dict(action='projects',path='/'),
                    dict(action='read',threadId=uid(1),cursor='-1'),dict(action='threads',includeArchived=1),
                    dict(action='read',threadId=uid(1),query='ignored'),dict(action='delete'),dict(action=[]),None):
            with self.subTest(bad=bad),self.assertRaises(DeskError):history.lookup(self.scope,bad)
        with self.assertRaises(DeskError):history.lookup('off',dict(action='projects'))
        stop=threading.Event()
        stop.set()
        with self.assertRaises(DeskError):history.lookup('all',dict(action='threads'),stop)
        path=self.home/'thread_history_1.sqlite'
        path.rename(self.root/'outside')
        path.symlink_to(self.root/'outside')
        with self.assertRaises(DeskError):self.find('read',threadId=uid(1))
        self.settings['projectless-thread-ids']=[{}]
        self.update('projectless-thread-ids')
        with self.assertRaises(DeskError):self.find('threads')

    def test_off_by_default_and_own_history_only(self):
        self.assertEqual(self.call('sync')['defaults']['codex_history'],'off')
        self.assertIsNone(self.call('sync')['rooms'][0]['codex_history'])
        prefs=dict(profiles=self.profiles,recipient='both',theme='system',commands=False,search=False,future=0)
        self.call('preferences',**prefs,codex_history=['b','a','a'])
        self.call('preferences',**prefs)
        self.st=Store(self.st.root)
        self.assertEqual(self.call('sync')['defaults']['codex_history'],['a','b'])
        self.call('send',body='@all 之前讨论过吗？')
        for role in self.profiles:
            job=self.st.claim(role)
            self.assertFalse(job['commands'] or job['search'] or job['codex_memory'])
            self.assertEqual(self.st.history_allowed(job),role=='codex')
            for pure in (False,True):
                prompt=agents.prompt(dict(job,pure_mode=pure))
                self.assertEqual('read_codex_history' in prompt,role=='codex')
                self.assertNotIn('read_codex_memory',prompt)
            self.st.finish(job,'已回复')
            self.assertFalse(self.st.history_allowed(job))
        self.call('codex_history',value='off')
        self.call('aside',body='私聊',who='codex')
        job=self.st.claim('codex')
        self.assertFalse(self.st.history_allowed(job))
        self.st.finish(job,'私聊答复')
        self.call('codex_history',value=None)
        self.assertIsNone(self.call('sync')['rooms'][0]['codex_history'])
        for v in ([],True,'yes',['../x'],[1],{'all':True}):
            with self.assertRaises(DeskError):self.call('codex_history',value=v)
        other=self.call('create',title='限定范围',profiles=self.profiles,codex_history=['b'],body='@codex 你好')
        self.assertEqual(self.st.claim('codex')['codex_history'],history_scope(['b']))
        self.assertNotEqual(other['room'],self.room)

    def test_change_scopes_while_running_avoids_steer_and_reuse(self):
        self.call('codex_history',value=['a'])
        self.call('send',body='@codex 看项目')
        first=self.st.claim('codex')
        self.st.record_session(first,uid(101),{})
        self.assertTrue(self.st.history_allowed(first))
        self.call('codex_history',value=['b'])
        self.assertFalse(self.st.history_allowed(first))
        self.call('send',body='@codex 看另一个项目')
        self.assertEqual(self.st.pending_mentions(first),[])
        self.st.finish(first,'公开结果')
        second=self.st.claim('codex')
        self.assertEqual(first['folder'],second['folder'])
        self.assertNotIn('continuing',clients.incremental(second,second['previous']))
        with self.assertRaises(DeskError):self.st.record_session(second,uid(101),{})

    def test_migration_does_not_reopen_old_shared_excerpts(self):
        self.call('send',body='@gemini 旧版提问')
        first=self.st.claim('gemini')
        self.st.record_session(first,uid(100),{})
        self.st.finish(first,'回答')
        self.call('send',body='@gemini 后续')
        second=self.st.claim('gemini')
        self.st.record_session(second,uid(100),{})
        self.st.finish(second,'后续答复')
        with self.st.db(True) as db:
            db.execute('ALTER TABLE turns ADD COLUMN app_ref TEXT')
            db.execute("UPDATE turns SET app_ref='old' WHERE id=?",(first['id'],))
            for table in ('attempts','rooms','preferences'):
                db.execute('ALTER TABLE '+table+' DROP COLUMN codex_history')
        self.st=Store(self.st.root)
        self.call('send',body='@gemini 新版')
        job=self.st.claim('gemini')
        self.assertNotIn('continuing',clients.incremental(job,job['previous']))
        self.assertIn('后续答复',str(job['context']))
        self.assertNotIn('app_ref',job)
        self.assertNotIn('codexReference',agents.prompt(job))
        with self.assertRaises(DeskError):self.st.record_session(job,uid(100),{})

    def test_dynamic_tool_is_bound_to_the_active_turn_and_not_shared(self):
        class Host:
            def __init__(self):
                self.events=queue.Queue()
                self.results=[]
            def start(self,*a,**kw):
                self.options=kw
                return uid(112)
            def call(self,method,params,**kwargs):
                assert method=='turn/start'
                self.request=params
                base=dict(threadId=self.active,turnId='current')
                request=dict(base,tool='read_codex_history',arguments={'action':'read','threadId':uid(1)})
                for i,change in enumerate([{'threadId':'wrong'},{'turnId':'wrong'},{'namespace':'other'},
                        {'tool':'read_codex_memory'},{'arguments':dict(action='read',threadId=uid(2))},{}]):
                    self.events.put(dict(id=i,method='item/tool/call',params=dict(request,**change)))
                self.events.put(dict(method='item/completed',params=dict(base,item=dict(type='agentMessage',text='公开结果'))))
                self.events.put(dict(method='turn/completed',params=dict(base,turn=dict(id='current',status='completed'))))
                return {'turn':{'id':'current'}}
            def write(self,msg):
                self.results.append(msg['result'])
            def close(self):pass
            def alive(self):return True
            def forget(self,*args):pass
        host=Host()
        pool=clients.Clients(self.st)
        self.addCleanup(pool.close)
        self.call('peer_mode',value='auto')
        self.call('codex_history',value=['a'])
        self.call('send',body='@codex 请查看上次讨论')
        job=self.st.claim('codex')
        with patch('clients.CodexHost',return_value=host):
            _,body=pool.generate(job,lambda *a:self.st.progress(job,*a),threading.Event())
        self.assertTrue(host.options['history'])
        self.assertFalse(host.options['memory'])
        self.assertEqual([r['success'] for r in host.results],[False]*5+[True])
        self.assertIn('实验结果 alpha',str(host.results[-1]))
        self.assertNotIn('SECRET',str(host.results))
        self.st.finish(job,body)
        peer=self.st.claim('gemini')
        self.assertEqual(peer['codex_history'],'off')
        self.assertIn('公开结果',agents.prompt(peer))
        self.assertNotIn('read_codex_history',agents.prompt(peer))
        self.assertIn('已读取 5 条问答消息',str(self.call('sync')))
        for data in (peer,host.request,self.call('sync'),self.st.receive(self.room,'gemini',0)):
            self.assertNotIn('实验结果 alpha',str(data))
            self.assertNotIn('讨论 - 4',str(data))

    @unittest.skipUnless(agents.CODEX.is_file(),'Codex CLI not installed')
    def test_installed_cli_accepts_both_dynamic_tools_in_disposable_home(self):
        home=self.root/'Desk'
        (home/'Codex').mkdir()
        (home/'Codex/config.toml').write_text('cli_auth_credentials_store = "file"\n')
        with patch('clients.client_env',return_value={'PATH':'/usr/bin:/bin','HOME':str(home),'LANG':'en_US.UTF-8'}):
            host=clients.CodexHost(False,False,root=home)
            self.addCleanup(host.close)
            with patch.object(host,'call',wraps=host.call) as calls:
                self.assertTrue(host.start('gpt-6.3-astra',False,False,memory=True,history=True))
            self.assertEqual(calls.call_args.args[0],'thread/start')
            self.assertEqual([t['name'] for t in calls.call_args.args[1]['dynamicTools']],
                             ['read_codex_memory','read_codex_history'])
            self.assertEqual(host.proc.args[1],'app-server')

    @unittest.skipUnless(agents.CODEX.is_file(),'Codex CLI not installed')
    def test_cli_tool_round_trip_after_restart_and_revocation(self):
        """Real app-server, loopback Responses fixture, disposable home, no sign-in."""
        requests=[]
        class Fixture(BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass
            def do_POST(self):
                if self.path!='/v1/responses':
                    return self.send_error(404)
                requests.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
                n=str(len(requests))
                if n in ('1','3'):
                    item=dict(type='function_call',id='fc_'+n,call_id='call_'+n,name=history.TOOL['name'],
                              arguments=json.dumps(dict(action='read',threadId=uid(1))))
                else:
                    item=dict(type='message',id='msg_'+n,role='assistant',phase='final_answer',
                              content=[dict(type='output_text',text='模拟回答 '+n)])
                self.send_response(200)
                self.send_header('Content-Type','text/event-stream')
                self.end_headers()
                for event in (dict(type='response.created',response=dict(id='resp_'+n)),
                              dict(type='response.output_item.done',item=item),
                              dict(type='response.completed',response=dict(id='resp_'+n,status='completed',
                                   usage=dict(input_tokens=30,output_tokens=5,total_tokens=35)))):
                    self.wfile.write(('data: '+json.dumps(event)+'\n\n').encode())
        try:
            service=HTTPServer(('127.0.0.1',0),Fixture)
        except PermissionError:
            self.skipTest('Loopback listener unavailable')
        self.addCleanup(service.server_close)
        threading.Thread(target=service.serve_forever,daemon=True).start()
        self.addCleanup(service.shutdown)
        home=self.st.root/'Codex'
        home.mkdir()
        (home/'config.toml').write_text(f'''model_provider = "fixture"
cli_auth_credentials_store = "file"
[model_providers.fixture]
name = "Local fixture"
base_url = "http://127.0.0.1:{service.server_port}/v1"
wire_api = "responses"
requires_openai_auth = false
supports_websockets = false
request_max_retries = 0
stream_max_retries = 0
''')
        env=dict(PATH='/usr/bin:/bin',HOME=str(self.root),LANG='en_US.UTF-8',NO_PROXY='localhost,127.0.0.1')
        self.st.configure(self.room,dict(self.profiles,codex=dict(model='gpt-6.3-astra',effort='low')))
        self.call('permissions',value=dict(search=False,commands=False))
        self.call('codex_history',value=['a'])
        with patch('clients.client_env',return_value=env),patch('clients.TIMEOUT',10):
            for n in (2,4,5):
                if n==5:
                    self.call('codex_history',value='off')
                self.call('send',body='@codex 查看示例 '+str(n))
                job=self.st.claim('codex')
                pool=clients.Clients(self.st)
                try:
                    _,body=pool.generate(job,lambda *a:self.st.progress(job,*a),threading.Event())
                    self.st.finish(job,body)
                finally:
                    pool.close()
                self.assertEqual(body,'模拟回答 '+str(n))
        for call in (1,3):
            data=requests[call-1]
            definitions=[v for v in data['input'] if v.get('type')=='additional_tools'] or data.get('tools')
            self.assertIn(history.TOOL['name'],str(definitions))
            output=next(v for v in requests[call]['input'] if v.get('type')=='function_call_output'
                        and v['call_id']=='call_'+str(call))
            self.assertIn('实验结果 alpha',str(output))
            self.assertNotIn('SECRET',str(output))
        self.assertNotIn(history.TOOL['name'],str(requests[-1]))
        self.assertNotIn('实验结果 alpha',str(requests[-1]))
        with self.st.db() as db:
            a,b,c=[r[0] for r in db.execute('SELECT native FROM session_history ORDER BY attempt')]
            self.assertEqual(a,b)
            self.assertNotEqual(b,c)
