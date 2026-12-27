"""Protocol examples and concurrency checks. Never contact a real model or quota endpoint."""
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
import uuid
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import agents
from quota import windows,Quotas
from store import Store,now


class QuotaTest(unittest.TestCase):
    def test_window_direction_filter_and_missing_reset(self):
        codex=windows('codex',{'rateLimits':{
            'primary':{'windowDurationMins':10080,'usedPercent':25,'resetsAt':946684800},
            'secondary':None},'accountId':'unrelated'})
        self.assertEqual(codex,[{'minutes':10080,'remaining':75,'reset':946684800000}])
        gemini=windows('gemini',{'status':'SUCCESS','command':{'data':{'groups':[{
            'buckets':[dict(id='gemini-weekly',window='weekly',remaining_fraction=1),
                       dict(id='gemini-5h',window='5h',remaining_fraction=.87654321,reset_time='2000-01-01T05:00:00Z'),
                       dict(id='3p-5h',window='5h',remaining_fraction=.1)]}]}}})
        self.assertEqual(gemini,[dict(minutes=300,remaining=87.654321,reset=946702800000),
                                 dict(minutes=10080,remaining=100,reset=None)])
        self.assertFalse(windows('codex',{'rateLimits':{'primary':{'windowDurationMins':300,'usedPercent':-2}}}))
        self.assertFalse(windows('gemini',{'status':'FAILURE'}))

    def test_nonblocking_cached_refresh_with_failure(self):
        wait=threading.Event()
        calls=[]
        def read(who):
            calls.append(who)
            wait.wait(2)
            if len(calls)>2:
                raise OSError('private diagnostic')
            return [dict(minutes=300,remaining=98,reset=None)]
        q=Quotas(read)
        self.addCleanup(q.close)
        self.assertFalse(calls)
        self.assertTrue(q.snapshot(True)['codex']['busy'])
        q.snapshot(True,True)
        wait.set()
        def ready():
            for _ in range(120):
                d=q.snapshot()
                if not any(v['busy'] for v in d.values()):
                    return d
                time.sleep(.01)
            self.fail('no quota response')
        self.assertFalse(ready()['gemini']['error'])
        q.snapshot(True)
        self.assertCountEqual(calls,['gemini','codex'])
        q.snapshot(True,True)
        result=ready()
        self.assertTrue(result['codex']['error'])
        self.assertEqual(result['gemini']['windows'][0]['remaining'],98)
        self.assertNotIn('private diagnostic',str(result))


class ActivityTest(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.st=Store(temp.name)
        self.profiles={w:{'name':w,'model':w,'effort':'high'} for w in ('codex','gemini')}
        self.room,_=self.st.create('可见',profiles=self.profiles,body='@all 开始')

    def feed(self,job,*lines):
        stream=agents.Stream(job,lambda *args:self.st.progress(job,*args))
        for line in lines:
            stream.line(json.dumps(line))
        return stream

    def item(self,index=0):
        return self.st.snapshot(self.room)['turns'][index]

    def test_public_codex_activity_and_missing_usage(self):
        self.st.control(self.room,'pure_mode',False)
        job=self.st.claim('codex')
        s=self.feed(job,{'type':'thread.started'},{'type':'turn.started'},
            {'type':'item.completed','item':{'id':'item_0','type':'reasoning','text':'公开摘要'}},
            {'type':'item.completed','item':{'type':'agent_message','phase':'commentary','text':'进展内容'}},
            {'type':'item.completed','item':{'id':'item_2','type':'raw_reasoning','text':'拒绝保存'}},
            {'type':'item.completed','item':{'id':'item_3','type':'reasoning','content':[],'text':'拒绝保存'}},
            {'type':'item.completed','item':{'type':'agent_message','phase':'commentary','text':'sk-'+'Q'*21}},
            {'type':'error','message':'Reconnecting 1/3 拒绝保存'},
            {'type':'item.completed','item':{'type':'agent_message','phase':'final_answer','text':'摘要：说明\n答案'}},
            {'type':'turn.completed','usage':dict(input_tokens=300,cached_input_tokens=200,
             output_tokens=66,reasoning_output_tokens=50,other='拒绝保存')})
        self.st.finish(job,'答案',s.summary)
        turn=self.item()
        self.assertNotIn('拒绝保存',str(turn))
        self.assertNotIn('sk-',str(turn))
        for word in ('公开摘要','进展内容','重试'):
            self.assertIn(word,str(turn))
        self.assertEqual(turn['attempts'][0]['metrics']['usage'],
                         dict(total=366,input=300,cached=200,output=66,thinking=50))
        self.assertEqual(s.summary,'说明')
        self.assertEqual(agents.token_usage({'input_tokens':True,'output_tokens':-1}),{})
        self.assertEqual(agents.token_usage(None),{})
        self.assertNotIn('进展内容',str(self.st.receive(self.room,'gemini')))
        self.st.send(self.room,'me','@codex 新问题',None,trigger=True)
        self.assertNotIn('进展内容',agents.prompt(self.st.claim('codex')))

    def test_gemini_running_and_terminal_replacement(self):
        job=self.st.claim('gemini')
        def step(k,total,kind='agent_response',state='DONE'):
            return dict(event='step_update',step_update=dict(step_index=k,step_type=kind,state=state,
                        usage=dict(input_tokens=100,output_tokens=total-100,thinking_tokens=5,
                                   cache_read_tokens=50,total_tokens=total)))
        s=self.feed(job,dict(event='init',init={}),
            dict(event='step_update',step_update=dict(step_type='thinking',text_delta='不要存储')),
            step(3,104,state='ACTIVE'),step(3,110),step(4,102,'checkpoint'))
        self.assertEqual(self.item(1)['attempts'][0]['metrics']['usage']['total'],212)
        self.assertFalse(s.metrics.get('settled'))
        s.line(json.dumps(dict(event='result',result=dict(status='SUCCESS',response='摘要：最终摘要\n最终正文',
             usage=dict(input_tokens=200,output_tokens=20,total_tokens=220,cache_read_tokens=100,thinking_tokens=8)))))
        self.st.finish(job,'最终正文',s.summary)
        turn=self.item(1)
        self.assertNotIn('不要存储',str(turn))
        m=turn['attempts'][0]['metrics']
        self.assertTrue(m['settled'])
        self.assertEqual(m['usage'],dict(input=200,output=20,total=220,cached=100,thinking=8))
        self.assertLessEqual(m['ready'],m['firstPublic'])
        self.assertLessEqual(m['firstPublic'],m['terminal'])

    def test_retry_pause_and_restart_keep_separate_totals(self):
        a=self.st.claim('codex')
        self.st.progress(a,'partial','',dict(usage={'total':7}))
        self.st.change_turn(self.room,a['id'])
        self.st.change_turn(self.room,a['id'],True)
        b=self.st.claim('codex')
        self.st.finish(a,'late')
        self.st.progress(a,'late','',dict(usage={'total':50}))
        self.st.progress(b,'current','',dict(usage={'total':12}))
        self.assertEqual(self.item()['stage'],'current')
        self.st.control(self.room,'pause',True)
        self.st=Store(self.st.root)
        attempts=self.item()['attempts']
        self.assertEqual([a['metrics']['usage']['total'] for a in attempts],[7,12])
        self.assertTrue(all(a['ended'] and a['state']=='cancelled' for a in attempts))
        self.st.control(self.room,'delete','可见')
        with self.st.db() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM attempts').fetchone()[0],0)

    def test_external_usage_is_never_assigned_to_the_room(self):
        job=self.st.claim('gemini')
        self.st.finish(job,'完成')
        q=Quotas(lambda who:[dict(minutes=300,remaining=47.12,reset=now()+60000)])
        self.addCleanup(q.close)
        q.snapshot(True)
        for _ in range(80):
            if not q.snapshot()['gemini']['busy']:
                break
            time.sleep(.01)
        self.assertTrue(q.snapshot()['gemini']['windows'])
        self.assertNotIn('remaining',str(self.item(1)))
        self.assertNotIn('delta',str(self.item(1)))
        self.assertNotIn('points',str(self.st.receive(self.room,'codex')))

    def test_success_does_not_wait_for_a_stalled_pipe(self):
        from clients import Clients
        job=self.st.claim('gemini')
        event=dict(event='result',result=dict(status='SUCCESS',response='答案',
                         conversation_id=str(uuid.uuid4()),usage=dict(input_tokens=2,output_tokens=3)))
        echo=[sys.executable,'-I','-c','import sys,time;sys.stdin.readline();print('+repr(json.dumps(event))+',flush=True);time.sleep(20)']
        clients=Clients(self.st)
        self.addCleanup(clients.close)
        with patch('clients.gemini_command',return_value=echo):
            start=time.monotonic()
            result=clients.generate(job,lambda *args:None,threading.Event())
            self.assertLess(time.monotonic()-start,3)
        self.assertEqual(result,('','答案'))
