"""Incremental refreshes are valid only for consecutive progress versions."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from desktop import dispatch
from store import Store,PEER


class ProgressDelta(unittest.TestCase):
    def setUp(self):
        home=tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.st=Store(home.name)
        p={w:dict(model=w,effort='low') for w in PEER}
        self.rid,_=self.st.create('长讨论',profiles=p,body='@all 开始',peer_mode='off')
        self.a,self.b=(self.st.claim(w) for w in PEER)

    def read(self,version=0):
        return dispatch(self.st,{'action':'sync','room':self.rid,'known':version,'incremental':True},models={'codex':[]})

    def test_only_incremental_consecutive_events(self):
        first=self.read()
        v=first['rooms'][0]['version']
        self.st.progress(self.a,'联网','检索',dict(usage={'total':30}))
        self.st.progress(self.b,'等待')
        self.st.progress(self.a,'继续检索')
        partial=self.read(v)
        self.assertNotIn('turns',partial)
        self.assertNotIn('messages',partial)
        self.assertNotIn('studies',partial)
        self.assertEqual({p['attempt'] for p in partial['progress']},{self.a['attempt'],self.b['attempt']})
        self.assertEqual({p['stage'] for p in partial['progress']},{'等待','继续检索'})
        self.assertIn('messages',self.st.snapshot(self.rid,v))
        self.st.finish(self.a,'第一次答复')
        self.st.progress(self.b,'仍在等待')
        self.assertIn('messages',self.read(partial['rooms'][0]['version']))
        self.assertIn('messages',self.read(v))

    def test_other_process_restart_and_retry(self):
        v=self.read()['rooms'][0]['version']
        self.st.progress(self.a,'等待')
        independent=Store(self.st.root)
        self.assertIn('messages',independent.snapshot(self.rid,v,True))
        independent.send(self.rid,'me','@codex 补充',None,trigger=True)
        self.st.progress(self.b,'联网')
        self.assertIn('补充',str(self.read(v)['messages']))
        self.st.finish(self.b,error='中断')
        v=self.read()['rooms'][0]['version']
        self.st.change_turn(self.rid,self.b['id'],True)
        b=self.st.claim('gemini')
        self.st.progress(self.b,'过时')
        self.st.progress(b,'重新接收')
        data=self.read(v)
        self.assertNotIn('progress',data)
        self.assertNotIn('过时',str(data))
