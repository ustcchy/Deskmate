"""Local, synthetic desktop indexes and CLI events only. No real conversations or model calls."""
import json
from pathlib import Path
import queue
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from test_codex_history import sample, uid
from test_seminar import MODELS, PLAN
import agents
import clients
import codex_history
from desktop import dispatch
import seminar_history as history
from seminar_protocol import SPEAKERS, config_patch, dumps
from store import DeskError, Store


def desktop_index(home):
    home.mkdir(parents=True)
    path=home.parent/'writer.db'
    with sqlite3.connect(path) as db:
        db.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA user_version=3;
            CREATE TABLE conversation_summaries(conversation_id,title,step_count,parent_conversation_id,
                nesting_depth,killed,last_modified_time);
            CREATE VIRTUAL TABLE conversations_fts USING fts5(conversation_id UNINDEXED,chunk_index UNINDEXED,
                chunk_first_step UNINDEXED,chunk_last_step UNINDEXED,archived UNINDEXED,user_body,agent_body,
                user_step_byte_offsets UNINDEXED,agent_step_byte_offsets UNINDEXED);
        """)
        for n in range(21,28):
            sid=uid(n)
            if n!=24:
                db.execute('INSERT INTO conversation_summaries VALUES(?,?,?,?,?,?,?)',
                    (sid,'窗口'+str(n),16,uid(21) if n==23 else '',int(n==23),int(n==25),100-n))
            if n!=26:
                db.execute('INSERT INTO conversations_fts VALUES(?,?,?,?,?,?,?,?,?)',
                           (sid,-1,0,0,int(n==22),'SECRET_META','',None,None))
            text='测量 🐟\n'
            body=text+'再问'
            db.execute('INSERT INTO conversations_fts VALUES(?,?,?,?,?,?,?,?,?)',
                       (sid,0,0,6,int(n==22),body,'均值\n波动' if n==21 else 'SECRET_OTHER',
                        json.dumps([[0,0],[4,len(text.encode()) if n!=27 else 2]]).encode(),
                        b'[[3,0],[5,7]]' if n==21 else b'[[5,0]]'))
            db.execute('INSERT INTO conversations_fts VALUES(?,?,?,?,?,?,?,?,?)',
                       (sid,1,7,13,int(n==22),'API_KEY=SECRET_CREDENTIAL_123456','终稿',b'[[8,0]]',b'[[12,0]]'))
    db.close()
    # Some SQLite builds keep empty WAL sidecars even after the last writer closes.
    # Supply only the checkpointed main file, as with a read-only desktop index.
    result=home/'conversation_summaries.db'
    result.write_bytes(path.read_bytes())
    return result


class SeminarHistory(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.home=self.root/'.codex'
        sample(self.home)
        agy=self.root/'.gemini'/'antigravity'
        self.index=desktop_index(agy)
        for p in [patch('recall.APP_HOME',self.home),patch('gemini_recall.APP_HOME',agy),
                  patch('seminar_history.DEFAULT_DIR',self.root/'Tongzhuo'),
                  patch('clients.system_proxy',return_value={}),patch('agents.system_proxy',return_value={})]:
            p.start()
            self.addCleanup(p.stop)
        self.st=Store(self.root/'Tongzhuo-Preview')
        self.s=self.st.seminar
        self.s.models=MODELS
        self.s.defaults(dict(people=dict(chair=dict(history=dict(client=['a'],desk='all')),
            a=dict(provider='codex',history=dict(client=['a'])),
            b=dict(provider='gemini',history=dict(client=[uid(21)],desk='all')))))
        self.rid=self.s.create()
        self.stop=threading.Event()

    def op(self,op,**kwargs):
        return dispatch(self.st,dict(action='seminar',room=self.rid,op=op,**kwargs),models=MODELS)

    def view(self):
        return self.st.snapshot(self.rid)['seminar']

    def change(self,**scopes):
        m=self.view()
        people=(m['proposed'] or m['config'])['people']
        self.op('set_history',revision=m['revision'],people={
            k:dict(provider=people[k]['provider'],history=scopes.get(k,people[k].get('history',{})))
            for k in SPEAKERS})

    def get(self,who='chair',side=False):
        job=self.st.claim(who,room=self.rid,private=side)
        self.assertTrue(job)
        return job

    def start(self):
        self.op('send',body='筹备')
        self.st.finish(self.get(),dumps(dict(action='plan',message='计划',plan=PLAN)))
        self.op('start',revision=self.view()['revision'])

    def lookup(self,source,scope,action,**kw):
        return history.lookup(source,scope,dict(action=action,**kw),self.st.root,self.rid,self.stop)

    def test_attached_chats_inherit_only_unambiguous_local_parents(self):
        with sqlite3.connect(self.home/'state_5.sqlite') as db:
            db.execute('ALTER TABLE threads ADD COLUMN attached_thread_parent_id TEXT')
            for n,parent in [(3,1),(2,1),(4,1),(5,1),(6,1),(7,1),(8,3),(9,1),(10,1),(11,1),(12,12)]:
                db.execute("UPDATE threads SET attached_thread_parent_id=?,cwd='/generic' WHERE id=?",
                           (uid(parent),uid(n)))
        def read(action,**kw):
            return self.lookup('codex',['a'],action,**kw)['threads']
        main,side,nested=read('threads')
        self.assertEqual((main['sideCount'],side['sideCount'],nested['parentThreadId']),(1,1,uid(3)))
        self.assertEqual(read('sides',threadId=uid(1)),[side])
        self.assertEqual(read('sides',threadId=uid(3)),[nested])
        self.assertEqual(len(read('sides',threadId=uid(1),includeArchived=True)),2)
        self.assertIn('allowed',str(self.lookup('codex',['a'],'read',threadId=uid(3))))
        with self.assertRaises(DeskError):
            self.lookup('codex','all','read',threadId=uid(2))
        with sqlite3.connect(self.home/'state_5.sqlite') as db:
            db.execute('UPDATE threads SET archived=1 WHERE id=?',(uid(1),))
        self.assertEqual(read('threads'),[])

    def test_gemini_uses_only_indexed_text_utf8_paging_and_archived_scope(self):
        before=self.index.stat().st_mtime_ns
        choices=self.op('history_choices',source='gemini')['choices']
        self.assertEqual([c['id'] for c in choices],[uid(21),uid(22),uid(27)])
        def read(action,**kw):
            return self.lookup('gemini',[uid(21)],action,**kw)
        page=read('read',threadId=uid(21))
        self.assertEqual([m['body'] for m in page['messages']],['测量 🐟','均值','再问','波动','［已略去含疑似凭据的消息］','终稿'])
        self.assertNotIn('SECRET',str(page))
        self.assertIn('索引',page['notice'])
        hit=read('search',query='再问')['matches'][0]
        self.assertEqual(read('read',threadId=uid(21),cursor=hit['readCursor'])['messages'][-1]['body'],'波动')
        with patch.object(codex_history,'PAGE_CHARS',4):
            cursor=None
            chunks=[]
            while True:
                part=read('read',threadId=uid(21),cursor=cursor or '')
                chunks.insert(0,''.join(m['body'] for m in part['messages']))
                cursor=part['nextCursor']
                if not cursor:
                    break
                self.assertLess(len(chunks),20)
            self.assertEqual(''.join(chunks),''.join(m['body'] for m in page['messages']))
        with self.assertRaises(DeskError):
            read('read',threadId=uid(22),includeArchived=True)
        with self.assertRaises(DeskError):
            self.lookup('gemini','all','read',threadId=uid(22))
        self.assertIn('SECRET_OTHER',str(self.lookup('gemini','all','read',threadId=uid(22),includeArchived=True)))
        with self.assertRaises(DeskError):
            self.lookup('gemini','all','read',threadId=uid(27))
        self.assertEqual(self.index.stat().st_mtime_ns,before)
        self.assertEqual(list(self.index.parent.iterdir()),[self.index])
        with sqlite3.connect(self.index) as db:
            db.execute('PRAGMA user_version=4')
        with self.assertRaises(DeskError):
            self.lookup('gemini','all','threads')

    def test_preview_can_read_other_public_discussions_without_invites_or_private_messages(self):
        old=Store(self.root/'Tongzhuo')
        rid,_=old.create('上一版',body='公开答复')
        with old.db(True) as db:
            for state in ('brief','pending','blocked'):
                db.execute("""INSERT INTO messages(room,sender,target,body,created,status)
                    VALUES(?,'codex','me','SECRET_PRIVATE',0,?)""",(rid,state))
            db.execute("INSERT INTO seminars(room,config,state,report) VALUES(?,'{}','finished','公开报告')",(rid,))
        self.st.create('同库',body='另一个公开答复')
        self.start()
        self.assertEqual(len(self.lookup('desk','all','threads')['threads']),2)
        choices=self.op('history_choices',source='desk')['choices']
        prev=next(c['id'] for c in choices if c['name']=='上一版')
        other=next(c['id'] for c in choices if c['name']=='同库')
        page=self.lookup('desk',[prev],'read',threadId=prev)
        self.assertEqual([m['body'] for m in page['messages']],['公开答复','公开报告'])
        self.assertNotIn(rid,str((page,choices)))
        self.assertNotIn('SECRET',str(page))
        self.assertNotIn('另一个',str(self.lookup('desk',[prev],'search',query='答复')))
        with self.assertRaises(DeskError):
            self.lookup('desk',[prev],'read',threadId=other)
        with self.assertRaises(DeskError):
            self.lookup('desk',[other],'search',query='公开',cursor=prev+':1:0')
        self.assertEqual(history.choices('desk',old.root)[0]['id'],prev)
        self.stop.set()
        with self.assertRaises(DeskError):
            self.lookup('desk','all','threads')

    def test_role_and_source_grants_apply_to_later_turns_and_side_conversations(self):
        self.op('send',body='先谈别的')
        first=self.get()
        self.assertFalse(first['codex_memory'])
        self.assertNotIn(uid(21),agents.prompt(first))
        self.assertIn('read_desk_history',agents.prompt(first))
        self.st.record_session(first,uid(300),{})
        self.st.finish(first,dumps(dict(action='wait',message='继续吗')))
        self.assertFalse(self.st.history_allowed(first))
        self.op('send',body='回看一下')
        later=self.get()
        self.assertTrue(later['continuing'])
        self.assertTrue(self.st.history_allowed(later))
        self.assertIn('read_codex_history',agents.prompt(later))
        self.st.finish(later,dumps(dict(action='plan',message='计划',plan=PLAN)))
        self.change(chair={'client':'all'})
        self.op('start',revision=self.view()['revision'])
        a,b,scribe=self.get('a'),self.get('b'),self.get('scribe')
        self.assertTrue(self.st.history_allowed(a))
        self.assertFalse(self.st.history_allowed(a,'desk'))
        self.assertTrue(self.st.history_allowed(b,'gemini'))
        self.assertFalse(self.st.history_allowed(b))
        self.assertNotIn('read_codex_history',agents.prompt(b))
        self.assertNotIn(uid(21),agents.prompt(b))
        self.assertFalse(scribe['history'])
        self.assertFalse(self.st.history_allowed(scribe,'desk'))
        self.assertNotIn('read_codex_history',agents.prompt(scribe))
        self.op('aside',who='a',body='私下核对')
        side=self.get('a',True)
        self.assertTrue(self.st.history_allowed(side))
        self.assertNotEqual(a['folder'],side['folder'])
        self.st.record_session(side,uid(301),{})
        self.st.finish(side,'仅限侧边')
        self.change(a={})
        self.assertFalse(self.st.history_allowed(a))
        self.assertTrue(self.st.history_allowed(b,'gemini'))
        self.change(a={'client':['a']})
        self.assertFalse(self.st.history_allowed(a))
        self.op('aside',who='a',body='第二次核对')
        again=self.get('a',True)
        self.assertFalse(again['continuing'])
        self.assertTrue(self.st.history_allowed(again))
        with self.assertRaises(DeskError):
            self.st.record_session(again,uid(301),{})

    def test_models_and_stale_windows_cannot_grant_access(self):
        cfg=self.view()['config']
        for role in ('scribe','chair','a','b'):
            with self.assertRaises(DeskError):
                config_patch(cfg,dict(people={role:dict(history={'client':'all'})}),MODELS,proposal=True)
        with self.assertRaises(DeskError):
            self.s.defaults(dict(people=dict(scribe=dict(history={'desk':'all'}))))
        for bad in ({'client':['a']},{'desk':[]},{'codex':'all'},{'desk':['bad']}):
            with self.assertRaises(DeskError):
                self.change(b=bad)
        updated=config_patch(cfg,dict(people=dict(a=dict(provider='gemini'))),MODELS,proposal=True)
        self.assertFalse(history.grants(updated['people']['a']))
        self.change(chair={})
        with self.assertRaises(DeskError):
            self.op('set_history',revision=0,people={w:dict(provider='codex',history={}) for w in SPEAKERS})
        future=self.st.snapshot(self.s.create())['seminar']['config']
        self.assertEqual(future,cfg)
        for person in cfg['people'].values():
            person.pop('history')
        legacy=config_patch(cfg,{},MODELS)
        self.assertTrue(all(not history.grants(p) for p in legacy['people'].values()))

    def test_revocation_during_lookup_discards_result(self):
        self.op('send',body='查标题')
        job=self.get()
        stream=agents.Stream(job,lambda *a:None)
        def revoke(*a):
            self.change(chair={})
            return {'threads':['SECRET']}
        session=clients.Session.__new__(clients.Session)
        session.store=self.st
        with patch('seminar_history.lookup',side_effect=revoke),self.assertRaisesRegex(DeskError,'未授权'):
            session._history_page(job,stream,self.stop,'codex',dict(action='threads'))
        self.assertNotIn('SECRET',str(stream.metrics))

    def generate(self,job,client,fake):
        pool=clients.Clients(self.st)
        self.addCleanup(pool.close)
        with patch('agents.agy_executable',return_value='/mock/agy'),patch('clients.'+client,return_value=fake):
            summary,answer=pool.generate(job,lambda *a:self.st.progress(job,*a),self.stop)
        self.assertEqual(summary,'')
        self.st.finish(job,answer)
        with self.st.db() as db:
            return json.loads(db.execute('SELECT metrics FROM attempts WHERE id=?',(job['attempt'],)).fetchone()[0])

    def test_private_codex_tools_return_to_chair_only(self):
        self.st.create('前一次',body='先前结论')
        sid=self.op('history_choices',source='desk')['choices'][0]['id']

        class Host:
            def __init__(self):
                self.events=queue.Queue()
                self.results=[]
            def start(self,*args,**options):
                self.search=args[1]
                self.options=options
                return uid(346)
            def call(self,method,params,**kwargs):
                assert method=='turn/start'
                self.prompt=params['input'][0]['text']
                base=dict(threadId=self.active,turnId='current')
                for i,(tool,key) in enumerate([('codex',uid(2)),('gemini',uid(21)),('desk',sid),('codex',uid(1))]):
                    args=dict(action='read',threadId=key)
                    req=dict(base,tool='read_'+tool+'_history',arguments=args)
                    self.events.put(dict(id=i,method='item/tool/call',params=req))
                for item in [dict(type='reasoning',summary=['先前结论']),
                             dict(type='agentMessage',phase='commentary',text='实验结果 alpha'),
                             dict(type='agentMessage',text=dumps(dict(action='plan',plan=PLAN,message='已完成整理')))]:
                    self.events.put(dict(method='item/completed',params=dict(base,item=item)))
                self.events.put(dict(method='turn/completed',params=dict(base,turn=dict(id='current',status='completed'))))
                return {'turn':{'id':'current'}}
            def write(self,msg):
                self.results.append(msg['result'])
            def close(self):pass
            def forget(self,*a):pass
        host=Host()
        self.op('send',body='核对旧结论')
        metrics=self.generate(self.get(),'CodexHost',host)
        self.assertTrue(host.search)
        self.assertTrue(host.options['history'] and host.options['desk_history'])
        self.assertEqual([r['success'] for r in host.results],[False,False,True,True])
        self.assertIn('先前结论',str(host.results[2]))
        self.assertIn('实验结果 alpha',str(host.results[3]))
        self.assertNotIn('SECRET',str(host.results))
        self.assertEqual(metrics['historyReads'],dict(desk=1,codex=1))
        self.op('start',revision=self.view()['revision'])
        for text in (host.prompt,str(metrics),agents.prompt(self.get('b')),str(self.view())):
            self.assertNotIn('实验结果 alpha',text)
            self.assertNotIn('先前结论',text)

    def test_private_gemini_lookup_round_trip_and_usage(self):
        self.start()
        listing=dumps(dict(history=dict(source='gemini',action='threads')))
        reading=dumps(dict(history=dict(source='gemini',action='read',threadId=uid(21))))
        pipe=FakeGemini([listing,'```json\n'+reading+'\n```','只发布这个答复'])
        metrics=self.generate(self.get('b'),'Pipe',pipe)
        self.assertEqual(len(pipe.messages),3)
        self.assertNotIn('窗口21',pipe.messages[0])
        self.assertIn('窗口21',pipe.messages[1])
        self.assertIn('测量 🐟',pipe.messages[2])
        self.assertNotIn('SECRET',str(pipe.messages))
        self.assertEqual(metrics['historyReads'],dict(gemini=1))
        self.assertEqual(metrics['usage'],dict(input=18,output=12,total=30))
        public=self.st.snapshot(self.rid)['messages']
        self.assertIn('只发布这个答复',str(public))
        for key in ('historyResult','测量 🐟','窗口21',uid(21)):
            self.assertNotIn(key,str((public,metrics)))

    def test_gemini_rejects_cross_client_repeated_and_mixed_requests(self):
        self.start()
        job=self.get('b')
        q=dumps(dict(history=dict(source='gemini',action='threads')))
        for responses in [[q,q],[q.replace('gemini','codex')],['以下为查阅申请\n'+q]]:
            with self.assertRaises(DeskError):
                self.generate(job,'Pipe',FakeGemini(responses))
        self.assertNotIn('history',str(self.st.snapshot(self.rid)['messages']))


class FakeGemini:
    def __init__(self,answers):
        self.answers=iter(answers)
        self.messages=[]
        self.events=queue.Queue()

    def write(self,payload):
        self.messages.append(payload['message']['content'])
        response=next(self.answers)
        self.events.put(dict(event='step_update',conversation_id=uid(500),step_update=dict(
            step_type='agent_response',state='DONE',text_delta=response)))
        self.events.put(dict(event='result',conversation_id=uid(500),result=dict(
            status='SUCCESS',response=response,usage=dict(input_tokens=6,output_tokens=4))))

    def close(self):pass
