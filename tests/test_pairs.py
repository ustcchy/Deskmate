"""Two independent seats may share a provider, never a native thread or a private exchange."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from agents import prompt,validate
from store import Store,DeskError,PEER,recipient,provider
from clients import Clients
from desktop import dispatch
from test_clients import RPC,AGY


class Pairs(unittest.TestCase):
    def setUp(self):
        root=tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.st=Store(root.name)
        self.models={w:[dict(model=w,name=w,levels=['high','low'])] for w in PEER}

    def create(self,engine,**kw):
        profiles={w:dict(model=engine,provider=engine,effort=('high' if w==engine else 'low')) for w in PEER}
        return dispatch(self.st,dict(action='create',title='双助手',profiles=profiles,policy=dict(mode='room'),
                                      **kw),models=self.models)['room']

    def send(self,rid,text):
        return self.st.send(rid,'me',text,None,trigger=True)

    def test_aliases_and_global_default(self):
        self.assertEqual(recipient('> @a\n @B 好的','both','codex'),'gemini')
        self.assertEqual(recipient('mail@a @a + @b','codex','gemini'),'both')
        self.assertEqual(recipient('＠gpt','codex','codex'),'both')
        self.assertEqual(recipient('`@a`\n @gemini',None,'codex'),None)
        self.assertEqual(recipient('@a 好的','gemini'),'gemini')
        self.st.set_recipient('codex')
        rid=self.create('codex',default_recipient='gemini',body='test')
        self.assertEqual(self.st.waiting(rid),[(rid,'gemini',0)])
        self.assertEqual(self.st.snapshot(rid)['default_recipient'],'codex')
        self.assertEqual(self.st.snapshot(rid)['rooms'][0]['seat_recipient'],'gemini')
        dispatch(self.st,dict(action='recipient',seat_room=rid,value='both'))
        self.assertEqual(self.send(rid,'下一个')['target'],'both')

    def test_prompt_names_and_shared_quota(self):
        rid=self.create('codex',body='@A 开始',codex_memory=True,gemini_memory=True,
                        codex_history='all',peer_mode='mention',quota_stops={'codex:any':14,'gemini:any':12})
        job=self.st.claim('codex')
        self.assertIn('Codex A',prompt(job))
        self.assertIn('@b',prompt(job))
        self.st.finish(job,'@b 你先查证一下')
        pending=self.st.claim('gemini')
        self.assertEqual(pending['quota_stops'],{'codex:any':14})
        job=self.st.claim('gemini',(pending['preflight'],''))
        self.assertTrue(self.st.history_allowed(job))
        self.assertTrue(job['codex_memory'])
        self.assertFalse(job['gemini_memory'])
        self.assertEqual(provider(job),'codex')
        self.assertIn('Codex B',prompt(job))
        self.assertNotIn('Gemini',prompt(job))
        self.assertEqual(json.loads(prompt(job).splitlines()[-1])['public'][-1]['sender'],'a')
        self.st.control(rid,'codex_history','off')
        self.assertFalse(self.st.history_allowed(job))

    def test_gemini_a_cannot_query_codex(self):
        rid=self.create('gemini',body='@a 开始',codex_memory=True,gemini_memory=True,codex_history='all')
        job=self.st.claim('codex')
        self.assertEqual(provider(job),'gemini')
        self.assertTrue(job['gemini_memory'])
        self.assertFalse(job['codex_memory'])
        self.assertEqual(job['codex_history'],'off')
        self.assertFalse(self.st.history_allowed(job))
        self.assertNotIn('read_codex_',prompt(job))
        self.assertIn('Gemini A',prompt(job))
        for method,args in [(self.st.join,('codex',)),(self.st.room_info,('gemini',)),
                            (self.st.receive,('codex',)),(self.st.send,('codex','message','both'))]:
            with self.assertRaises(DeskError):
                method(rid,*args)
        with self.assertRaises(DeskError):
            self.st.configure(rid,{w:dict(model=w) for w in PEER})
        with self.assertRaises(DeskError):
            validate({w:dict(provider='wrong',model=w,effort='low') for w in PEER},self.models)

    def test_private_history_and_origins(self):
        rid=self.create('codex')
        self.st.aside(rid,'codex','给 A 的秘密')
        self.st.finish(self.st.claim('codex'),'A 的私聊')
        self.st.aside(rid,'gemini','给 B 的问题')
        b=self.st.claim('gemini')
        self.assertNotIn('秘密',prompt(b))
        self.assertFalse(b['context']['private'])
        self.st.finish(b,'B 的私聊')
        self.send(rid,'@all 汇合')
        for who in PEER:
            self.assertNotIn('私聊',json.dumps(self.st.claim(who)['context'],ensure_ascii=False))

    def test_real_subprocesses_stay_independent(self):
        popen=subprocess.Popen
        for engine in PEER:
            rid=self.create(engine,peer_mode='off',pure_mode=False)
            clients=Clients(self.st)
            self.addCleanup(clients.close)
            wire=RPC if engine=='codex' else AGY
            with patch('agents.agy_executable',return_value='/mock/agy'), \
                    patch('clients.subprocess.Popen',side_effect=lambda args,**kw:popen(
                        [sys.executable,'-I','-u','-c',wire],**kw)) as launch,patch('clients.system_proxy',return_value={}),patch('agents.system_proxy',return_value={}):
                native={}
                for n in range(2):
                    self.send(rid,'@all '+str(n))
                    for who in PEER:
                        job=self.st.claim(who,room=rid)
                        _,body=clients.generate(job,lambda *args:None,threading.Event())
                        self.st.finish(job,body)
                        session=clients.sessions[rid,who,'group']
                        self.assertEqual(bool(session.host),engine=='codex')
                        self.assertEqual(native.setdefault(who,session.native),session.native)
                self.assertEqual(launch.call_count,2)
                self.assertEqual(len(set(native.values())),2)
                self.assertEqual(len(self.st.workspace_names(rid)),2)
                clients.close()
                folders,sessions=self.st.control(rid,'delete','双助手')
                self.assertEqual(set(sessions),{(engine,sid) for sid in native.values()})
