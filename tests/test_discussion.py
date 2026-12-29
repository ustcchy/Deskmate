"""Integration tests run with isolated databases and no network calls."""
import concurrent.futures
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import agents
from desktop import dispatch
from store import Store,DeskError,recipient,now
from turns import Runner

MODELS=agents.catalog()
PROFILES={w:dict(model=items[0]['model'],effort=items[0]['default']) for w,items in MODELS.items()}

class Discussion(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.st=Store(self.root)
        self.room=self.create()

    def req(self,action,**kw):
        return dispatch(self.st,dict(action=action,room=self.room,**kw),models=MODELS)

    def create(self,**kw):
        return dispatch(self.st,dict(action='create',title='本地名称',profiles=PROFILES,**kw),models=MODELS)['room']

    def meta(self,rid=None):
        return next(x for x in self.st.snapshot()['rooms'] if x['id']==(rid or self.room))

    def messages(self):
        return self.st.snapshot(self.room)['messages']

    def finish(self,role,body='答复'):
        job=self.st.claim(role)
        self.assertIsNotNone(job)
        self.st.finish(job,body,'方法概述')
        return job

    def test_mentions(self):
        cases={'没有点名':'both','@codex给个建议':'codex','@all 你好':'both','问＠GeMiNi：继续':'gemini',
               '会议 @codex 和 @gemini':'both','@all @codex':'both','abc@codex.example':'both',
               '@geminix':'both','`@gemini` @codex':'codex','@codex.':'codex'}
        for text,target in cases.items():
            self.assertEqual(recipient(text),target)
        self.room=self.create(body='@codex 开始')
        self.assertEqual(self.messages()[0]['target'],'codex')
        self.assertIsNone(self.st.claim('gemini'))
        self.finish('codex')
        self.assertEqual(self.messages()[-1]['status'],'pending')
        self.assertIsNone(self.st.claim('codex'))

    def test_initial_model_selection(self):
        s=self.req('sync')
        self.assertEqual({v['role'] for v in s['members']},{'codex','gemini'})
        self.assertEqual(s['turns'],[])
        for profile in ({},{**PROFILES,'codex':dict(model='--help',effort='low')},
                        {**PROFILES,'gemini':dict(model='gemini-4-carbon',effort='xhigh')}):
            with self.assertRaises(DeskError):self.req('configure',profiles=profile)
        self.req('send',body='@all question')
        jobs=[self.st.claim(r) for r in PROFILES]
        turn=agents.codex_turn(jobs[0],'temporary')
        self.assertEqual(PROFILES['codex']['model'],turn['model'])
        self.assertEqual(PROFILES['codex']['effort'],turn['effort'])
        self.assertEqual(turn['approvalsReviewer'],'auto_review')
        with patch('agents.agy_executable',return_value='/mock/agy'):
            cmd=agents.gemini_command(jobs[1]['profile'],True,True)
        self.assertIn('gemini-4-neon-high',cmd)
        self.assertNotIn('question',' '.join(cmd))
        for data in [turn['input'][0]['text'],agents.gemini_payload(jobs[1])['message']['content']]:
            self.assertIn('question',data)
            self.assertNotIn(self.room,data)
            self.assertNotIn('本地名称',data)

    def test_default_route_and_explicit_overrides(self):
        self.assertEqual(self.req('sync')['default_recipient'],'both')
        self.req('recipient',value='gemini')
        self.st=Store(self.root)
        self.assertEqual(self.req('sync')['default_recipient'],'gemini')
        for text,expected in [('直接提问','gemini'),('@gpt 你好','codex'),('@Codex 和 @gpt','codex'),
                              ('@all 一起回答','both'),('再问一个','gemini'),('看 `@all` 这一行','gemini'),
                              ('@codex 和 @gemini','both'),('name@codex.example','gemini')]:
            self.req('send',body=text)
            post=self.messages()[-1]
            self.assertEqual(post['target'],expected)
            self.assertEqual(post['body'],text)
            turns=[x['role'] for x in self.req('sync')['turns'] if x['origin']==post['id']
                   or any(m['id']==post['id'] for m in x.get('mentions',[]))]
            self.assertCountEqual(turns,['codex','gemini'] if expected=='both' else [expected])
        self.assertEqual(len(self.req('sync')['turns']),2)
        self.req('defaults')
        self.assertEqual(self.req('sync')['default_recipient'],'gemini')
        for value in ('me','all','',True,None):
            with self.assertRaises(DeskError):self.req('recipient',value=value)
        self.assertEqual(self.req('sync')['default_recipient'],'gemini')

    def test_opening_and_private_routing(self):
        self.req('recipient',value='gemini')
        self.room=self.create(body='开场')
        self.assertEqual(self.messages()[0]['target'],'gemini')
        self.room=self.create(body='另一次开场',default_recipient='codex')
        self.assertEqual(self.messages()[0]['target'],'codex')
        self.room=self.create(body='@gemini 只问一次')
        self.assertEqual(self.messages()[0]['target'],'gemini')
        self.req('aside',who='gemini',body='@codex 这个词是什么意思？')
        self.assertEqual(self.req('sync')['turns'][-1]['role'],'gemini')
        self.req('send',body='普通问题')
        self.assertEqual(self.messages()[-1]['target'],'codex')
        self.req('recipient',value='both')
        self.req('send',body='所有人')
        self.assertEqual(self.messages()[-1]['target'],'both')

    def test_11_preferences_migration(self):
        folder=self.root/'v11'
        folder.mkdir()
        with sqlite3.connect(str(folder/'discussions.sqlite3')) as db:
            db.execute('CREATE TABLE preferences(id INTEGER PRIMARY KEY,future INTEGER NOT NULL DEFAULT 0)')
            db.execute('INSERT INTO preferences VALUES(1,3)')
        old=Store(folder)
        self.assertEqual(old.snapshot()['default_recipient'],'both')
        old.set_recipient('codex')
        data=Store(folder).snapshot()
        self.assertEqual((data['default_recipient'],data['future']),('codex',3))

    def test_no_duplicate_nonce_and_late_recipient_sees_new_public_reply(self):
        self.req('peer_mode',value='off')
        self.req('policy',value=dict(mode='room'))
        for _ in range(3):self.req('send',body='@all hello',nonce='same')
        c=self.finish('codex','先返回的回复')
        g=self.finish('gemini')
        self.assertEqual(c['context']['public'],g['context']['public'][:-1])
        self.assertEqual(g['context']['public'][-1],dict(sender='codex',body='先返回的回复'))
        self.assertEqual(len(self.messages()),3)
        for role in PROFILES:self.assertIsNone(self.st.claim(role))
        self.req('send',body='@gemini 再说说')
        self.assertIn('先返回',str(self.finish('gemini')['context']))
        self.assertIsNone(self.st.claim('codex'))

    def test_private_boundary_and_room_delete(self):
        public=self.req('send',body='@codex 公开内容')['id']
        self.finish('codex','未审核')
        pending=self.messages()[1]['id']
        with self.assertRaises(DeskError):
            self.req('aside',who='gemini',body='x',reference=pending)
        self.req('aside',who='codex',body='私问',reference=public)
        first=self.finish('codex','私答')
        self.assertEqual(first['context']['quote']['body'],'@codex 公开内容')
        self.assertNotIn('未审核',str(first['context']))
        self.req('aside',who='codex',body='上一个')
        followup=self.finish('codex')
        self.assertIn('私答',str(followup['context']))
        self.req('aside',who='gemini',body='另一位')
        self.assertNotIn('私答',str(self.finish('gemini')['context']))
        self.req('send',body='@codex 继续')
        self.assertNotIn('私答',str(self.finish('codex')['context']))
        for who in PROFILES:
            relay=self.st.receive(self.room,who,0)
            for secret in ('私问','私答','未审核','方法概述'):
                self.assertNotIn(secret,str(relay))
        self.assertEqual(len(self.messages()),4)
        second=self.create()
        with self.assertRaises(DeskError):
            self.st.aside(second,'codex','x',public)
        self.req('delete',value='本地名称')
        with self.st.db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM turns').fetchone()[0],0)
            self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())

    def test_time_and_post_limit(self):
        self.req('policy',value=dict(mode='minutes',amount=180))
        self.assertEqual(self.st.send(self.room,'codex','a','both')['status'],'sent')
        with patch('store.now',return_value=now()+181*60000):
            self.assertEqual(self.st.send(self.room,'codex','b','both')['status'],'pending')
        self.req('policy',value=dict(mode='posts',amount=2))
        self.assertEqual(self.st.send(self.room,'codex','PASSWORD=TEST_only_example','both')['status'],'pending')
        for i in range(3):
            self.assertEqual(self.st.send(self.room,'gemini',str(i),'both')['status'],'sent' if i<2 else 'pending')
        self.assertEqual(self.meta()['pending'],3)
        for amount in (-1,0,True,1.3,2**68):
            with self.assertRaises(DeskError):self.req('policy',value=dict(mode='rounds',amount=amount))

    def test_future_persistence_and_scope(self):
        old=self.create()
        self.req('policy',value=dict(mode='rooms',amount=3))
        self.assertEqual(self.req('sync')['future'],2)
        self.st=Store(self.root)
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            rooms=list(pool.map(lambda _:self.create(),range(4)))
        self.assertEqual(sum(bool(self.meta(r)['free_posts']) for r in rooms),2)
        self.assertEqual(self.req('sync')['future'],0)
        self.req('policy',value=dict(mode='always'))
        new=self.create()
        self.assertEqual(self.meta(new)['policy'],'inherited')
        self.assertEqual(self.meta(old)['policy'],'review')
        self.st.control(old,'policy',dict(mode='room'))
        self.req('defaults')
        self.assertEqual(self.meta(new)['policy'],'review')
        self.assertEqual(self.meta(old)['policy'],'room')
        self.assertEqual(self.meta(self.create())['policy'],'review')

    def test_round_count_revoke_and_retry(self):
        self.req('policy',value=dict(mode='rounds',amount=1))
        self.req('send',body='@all one')
        self.assertTrue(self.meta()['finishing_round'])
        self.req('send',body='@all two')
        for role in ('codex','gemini'):
            job=self.finish(role)
            self.assertEqual([m['body'] for m in job['context']['public'] if m.get('requested')],
                             ['@all one','@all two'])
        self.assertFalse(self.meta()['finishing_round'])
        self.assertEqual([m['status'] for m in self.messages()[2:]],['sent','sent'])
        self.req('send',body='@all 下一轮')
        for role in ('codex','gemini'):
            self.finish(role)
        self.assertEqual([m['status'] for m in self.messages()[-2:]],['pending','pending'])
        self.req('policy',value=dict(mode='rounds',amount=1))
        self.req('send',body='@codex three')
        job=self.st.claim('codex')
        self.st.finish(job,error='timeout')
        self.req('retry',id=job['id'])
        self.req('policy',value=dict(mode='review'))
        self.finish('codex')
        self.assertEqual(self.messages()[-1]['status'],'pending')
        with self.assertRaises(DeskError):self.req('retry',id=job['id'])

    def test_migration_from_v1(self):
        legacy=self.root/'old'
        legacy.mkdir()
        with sqlite3.connect(str(legacy/'discussions.sqlite3')) as db:
            db.executescript("""
              CREATE TABLE rooms (id TEXT PRIMARY KEY,title TEXT,created INTEGER,updated INTEGER,paused INTEGER DEFAULT 0,
              free_posts INTEGER DEFAULT 0,free_until INTEGER DEFAULT 0,version INTEGER DEFAULT 1,pinned INTEGER DEFAULT 0,
              seq INTEGER DEFAULT 0);
              CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT,room TEXT REFERENCES rooms ON DELETE CASCADE,
              sender TEXT,target TEXT,body TEXT,created INTEGER,status TEXT,seq INTEGER,released INTEGER,nonce TEXT,edited INTEGER DEFAULT 0);
              INSERT INTO rooms(id,title,created,updated,seq) VALUES('LEGACY','旧讨论',1,1,1);
              INSERT INTO messages(room,sender,target,body,created,status,seq,released) VALUES('LEGACY','me','both','已有记录',1,'sent',1,1);
            """)
        self.st=Store(legacy)
        self.room='LEGACY'
        self.assertIsNone(self.meta()['profiles'])
        self.req('send',body='保留手动')
        self.req('configure',profiles=PROFILES)
        self.assertEqual(self.req('sync')['turns'],[])
        self.req('send',body='@codex 请继续')
        self.assertIn('已有记录',str(self.finish('codex')['context']))
        self.assertEqual(self.messages()[0]['body'],'已有记录')

    def test_cancellation_and_pause_discard_late_answers(self):
        self.req('send',body='test')
        job=self.st.claim('codex')
        self.req('cancel',id=job['id'])
        self.st.finish(job,'不应出现')
        self.req('pause',value=True)
        self.req('pause',value=False)
        self.assertIsNone(self.st.claim('gemini'))
        self.assertEqual(len(self.messages()),1)
        self.req('retry',id=job['id'])
        self.st.interrupt_turns()
        self.assertIsNone(self.st.claim('codex'))

    def test_worker_parallelism_and_close(self):
        barrier=threading.Barrier(2,timeout=3)
        def double(job,report,stop):
            barrier.wait()
            report('正在处理问题')
            return '公开摘要','测试回答'
        runner=Runner(self.st,invoke=double)
        self.addCleanup(runner.close)
        dispatch(self.st,dict(action='send',body='@all',room=self.room),runner,MODELS)
        for _ in range(80):
            if len(self.messages())==3:break
            time.sleep(.05)
        self.assertEqual(len(self.messages()),3)
        self.assertEqual({t['summary'] for t in self.req('sync')['turns']},{'公开摘要'})

    def test_streams_real_pipes_and_no_hidden_events(self):
        self.req('pure_mode',value=False)
        self.req('send',body='@all')
        for role in PROFILES:
            job=self.st.claim(role)
            answer='摘要：选择合适的指标\n\n最终答案'
            events=([dict(type='item.completed',item=dict(type='reasoning',text='丢弃')),
                     dict(type='item.completed',item=dict(type='agent_message',text=answer)),dict(type='turn.completed')]
                    if role=='codex' else [
                    dict(event='init',init=dict(model='gemini-4-neon-high')),
                    dict(event='step_update',step_update=dict(step_type='thinking',text_delta='丢弃')),
                    dict(event='step_update',step_update=dict(step_type='agent_response',text_delta=answer)),
                    dict(event='result',result=dict(status='SUCCESS',response=answer))])
            public=[]
            from clients import Pipe,take
            pipe=Pipe([sys.executable,'-I','-u','-c','import sys\nfor line in sys.stdin:print(line.strip())'])
            stream=agents.Stream(job,lambda *args:public.append(args))
            try:
                for msg in events:
                    pipe.write(msg)
                    stream.line(json.dumps(take(pipe.events,time.monotonic()+4)))
                result=agents.split_answer(stream.output)
            finally:
                pipe.close()
            self.assertEqual(result,('选择合适的指标','最终答案'))
            self.assertNotIn('丢弃',str(public))
            self.assertIn('选择合适的指标',str(public))

if __name__=='__main__':
    unittest.main(verbosity=2)
