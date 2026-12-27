"""Synthetic memory stores and conversations. No personal data, credentials or paid turns."""
from pathlib import Path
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
import recall
from desktop import dispatch
from store import DeskError, Store


class Recall(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root=Path(td.name).resolve()
        self.home=self.root/'.codex'
        self.home.mkdir()
        for p in [patch('recall.APP_HOME',self.home),patch('clients.system_proxy',return_value={}),
                  patch('agents.system_proxy',return_value={})]:
            p.start()
            self.addCleanup(p.stop)
        self.store=Store(self.root/'desk')
        self.models={w:[dict(name=w,model=w,levels=['low'])] for w in ['codex','gemini']}
        self.profiles={w:dict(model=w,effort='low') for w in self.models}
        self.room=self.call('create',title='demo',profiles=self.profiles,peer_mode='off',policy={'mode':'room'})['room']
        self.sid=str(uuid.uuid4())
        self.ref=dict(id=self.sid,page=1,target='codex')

    def call(self,action,**params):
        return dispatch(self.store,dict(action=action,room=getattr(self,'room',''),**params),models=self.models)

    def write(self,name,text):
        fn=self.home/name
        fn.parent.mkdir(parents=True,exist_ok=True)
        fn.write_text(text)
        return fn

    def test_global_room_side_and_restart(self):
        self.assertFalse(self.call('sync')['defaults']['codex_memory'])
        self.call('preferences',profiles=self.profiles,recipient='both',future=0,theme='system',
                  search=False,commands=False,codex_memory=True)
        self.store=Store(self.store.root)
        self.assertTrue(self.call('sync')['defaults']['codex_memory'])
        self.call('send',body='@all 请回答')
        for role in self.models:
            job=self.store.claim(role)
            self.assertEqual(job['codex_memory'],role=='codex')
            self.assertEqual('read_codex_memory' in agents.prompt(job),role=='codex')
            self.assertFalse(job['commands'])
            self.store.finish(job,'答复')
        self.call('aside',who='codex',body='单聊')
        side=self.store.claim('codex')
        self.assertTrue(side['codex_memory'])
        self.store.finish(side,'私聊')
        self.call('codex_memory',value=False)
        self.call('send',body='@codex 后续')
        job=self.store.claim('codex')
        self.assertFalse(job['codex_memory'])
        self.assertNotIn('私聊',str(job['context']))
        self.call('codex_memory',value=None)
        self.assertIsNone(self.call('sync')['rooms'][0]['codex_memory'])
        with self.assertRaises(DeskError):
            self.call('codex_memory',value='on')

    def test_toggle_while_running_prevents_steer_and_reuse(self):
        self.call('codex_memory',value=True)
        self.call('send',body='@codex 开始')
        old=self.store.claim('codex')
        self.store.record_session(old,self.sid,{})
        self.call('codex_memory',value=False)
        self.call('send',body='@codex 再问')
        self.assertFalse(self.store.pending_mentions(old))
        self.store.finish(old,'公开答复')
        self.store=Store(self.store.root)
        new=self.store.claim('codex')
        self.assertFalse(new['codex_memory'])
        self.assertEqual(old['folder'],new['folder'])
        self.assertFalse(clients.incremental(new,new['previous']).get('continuing'))

    def test_latest_summary_search_pages_and_links(self):
        self.assertEqual(recall.memory_context(),{})
        self.write('memories/memory_summary.md','older')
        self.assertIn('older',str(recall.memory_context()))
        summary=self.write('memories_v2/memory_summary.md','newer')
        self.assertIn('newer',str(recall.memory_context()))
        summary.write_text('fresh')
        self.assertIn('fresh',str(recall.memory_context()))
        note='memories_v2/extensions/ad_hoc/notes/demo.md'
        self.write(note,'喜欢甜点\n'+'a'*recall.MEMORY_PAGE+'\n尾页')
        self.write('memories/rollout_summaries/one.md','喜欢海边')
        self.write('memories_v2/rollout_summaries/two.md','喜欢番茄')
        result=recall.read_memory({'query':'喜欢'})['text']
        for term in ['甜点','海边','番茄']:
            self.assertIn(term,result)
        pos=recall.read_memory({'path':note})['nextOffset']
        self.assertIn('尾页',recall.read_memory({'path':note,'offset':pos})['text'])
        secret=self.write('auth.json','PRIVATE')
        (self.home/'memories/MEMORY.md').symlink_to(secret)
        (self.home/'memories/extensions').symlink_to(self.home/'memories_v2/extensions')
        for path in ['auth.json','memories/../auth.json','memories/MEMORY.md',str(secret),
                     'memories/extensions/ad_hoc/notes/demo.md','memories_v2/rollout_summaries/../auth.json']:
            with self.assertRaises((DeskError,OSError)):
                recall.read_memory({'path':path})
        self.assertNotIn('PRIVATE',recall.read_memory({'query':'PRIVATE'})['text'])

    def test_manual_references_are_retired_for_all_recipients(self):
        for who in ('codex','gemini','both'):
            ref=dict(self.ref,target=who)
            with self.assertRaises(DeskError):
                self.call('send',body='@'+who+' '+self.sid,app_ref=ref)
            with self.assertRaises(DeskError):
                self.call('create',title='demo',profiles=self.profiles,body=self.sid,app_ref=ref)
            with self.assertRaises(DeskError):
                self.call('aside',who=who,body=self.sid,app_ref=ref)
        self.assertEqual(self.call('sync')['turns'],[])
        self.call('send',body='@all '+self.sid)
        for who in self.models:
            job=self.store.claim(who)
            self.assertEqual(job['codex_history'],'off')
            self.assertNotIn('app_ref',job)
            self.assertNotIn('codexReference',agents.prompt(job))

    def test_memory_tool_is_bound_to_turn_and_not_in_public_history(self):
        self.write('memories_v2/memory_summary.md','FAKE_SUMMARY')
        self.write('memories_v2/rollout_summaries/trace.md','FAKE_DETAIL')
        class Host:
            def __init__(self):
                self.events=queue.Queue()
                self.results=[]
                self.threads=[]
            def start(self,*args,**kw):
                self.threads.append(kw)
                return str(uuid.uuid4())
            def call(self,method,params,**kw):
                self.request=params
                base={'threadId':self.active,'turnId':'current'}
                for i,turn in enumerate(['different','current']):
                    self.events.put(dict(id=i,method='item/tool/call',params=dict(base,turnId=turn,
                        tool='read_codex_memory',arguments={'query':'FAKE_DETAIL'})))
                self.events.put(dict(method='item/completed',params=dict(base,item=dict(type='agentMessage',text='answer'))))
                self.events.put(dict(method='turn/completed',params=dict(base,turn=dict(id='current',status='completed'))))
                return {'turn':{'id':'current'}}
            def write(self,msg):
                self.results.append(msg['result'])
            def close(self):pass
            def alive(self):
                return True
            def forget(self,*a):
                pass
        host=Host()
        pool=clients.Clients(self.store)
        self.addCleanup(pool.close)
        with patch('clients.CodexHost',return_value=host):
            for enabled in (True,True,False):
                self.call('codex_memory',value=enabled)
                self.call('send',body='@codex synthetic')
                job=self.store.claim('codex')
                _,body=pool.generate(job,lambda *a:self.store.progress(job,*a),threading.Event())
                self.store.finish(job,body)
                self.assertEqual('FAKE_SUMMARY' in str(host.request),enabled)
                self.assertEqual('FAKE_DETAIL' in str(host.results[-1]),enabled)
                self.assertFalse(host.results[-2]['success'])
        self.assertEqual([p['memory'] for p in host.threads],[True,False])
        self.assertNotIn('FAKE_',str(self.call('sync')))
