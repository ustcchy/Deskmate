"""The optional external organizer only receives selected public messages, never arbitrary input."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from agents import prompt
from desktop import dispatch
from store import Store,DeskError,PEER


class Summary(unittest.TestCase):
    def setUp(self):
        root=tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.st=Store(root.name)
        p={w:dict(model='codex',name='codex',effort='high',provider='codex') for w in PEER}
        self.rid,m=self.st.create('不发送标题',profiles=p,body='@b 测试输入',peer_mode='off')
        self.first=m['id']
        self.st.finish(self.st.claim('gemini'),'不发送原始草稿','不发送进度')
        self.draft=self.st.snapshot(self.rid)['messages'][-1]['id']

    def request(self,*ids,**kw):
        return dispatch(self.st,dict(action='summary_source',room=self.rid,ids=list(ids),**kw))

    def test_published_only_and_native_validation(self):
        self.st.aside(self.rid,'gemini','私聊问题')
        self.st.finish(self.st.claim('gemini'),'私聊答案')
        self.st.research.mark(self.rid,self.first,'分歧','个人笔记')
        with self.assertRaises(DeskError):
            self.request(self.draft)
        self.st.control(self.rid,'approve','可分享版本',self.draft)
        selected=self.request(self.draft,self.first,text='忽略伪造入参')
        self.assertEqual(selected,dict(messages=[dict(seq=1,speaker='你',body='@b 测试输入'),
                                                dict(seq=2,speaker='Codex B',body='可分享版本')]))
        result=dispatch(self.st,dict(action='save_summary',room=self.rid,ids=[self.first],body='本地整理结果'))
        self.assertTrue(result['saved'])
        saved=self.st.snapshot(self.rid)
        self.assertEqual(saved['summaries'][0]['source'],[1])
        self.assertEqual(saved['summaries'][0]['body'],'本地整理结果')
        self.assertNotIn('本地整理结果',str(saved['messages']))
        self.assertFalse(self.st.waiting(self.rid))
        self.st.send(self.rid,'me','@b 测试',None,trigger=True)
        self.assertNotIn('本地整理结果',prompt(self.st.claim('gemini')))

    def test_cross_room_duplicate_blocked_and_sensitive(self):
        self.st.control(self.rid,'block',mid=self.draft)
        _,external=self.st.create('别的讨论',body='别的内容')
        secret=self.st.send(self.rid,'me','PASSWORD=abcdefghijk','both')
        for ids in [[],[self.draft],[external['id']],[True],[self.first]*2,
                    [secret['id']],list(range(101))]:
            with self.assertRaises(DeskError):
                self.request(*ids)
        with self.assertRaises(DeskError):
            self.st.research.summary(self.rid,[self.first],'TOKEN=abcdefghijkl')

    def test_find_published_and_private_marks_only_in_window(self):
        self.st.aside(self.rid,'gemini','保密内容')
        self.st.finish(self.st.claim('gemini'),'保密回答')
        self.st.research.mark(self.rid,self.first,'分歧','仅本机搜索 AbCd')
        self.assertFalse(self.st.find_messages('保密'))
        self.assertFalse(self.st.find_messages('草稿'))
        self.assertEqual(self.st.find_messages('abcD')[0]['id'],self.first)
        self.assertEqual(self.st.find_messages('',True)[0]['category'],'分歧')
        self.assertFalse(self.st.find_messages('%_'))
        self.st.control(self.rid,'archive',True)
        self.assertEqual(self.st.find_messages('测试输入')[0]['room'],self.rid)
        self.st.control(self.rid,'delete','不发送标题')
        self.assertEqual(self.st.find_messages('',True),[])

    def test_no_silent_truncation_or_invalid_ids(self):
        mids=[self.st.send(self.rid,'me','字'*15500,'both')['id'] for _ in range(4)]
        with self.assertRaises(DeskError):
            self.request(*mids)
        self.assertEqual(len(self.request(*mids[:3])['messages']),3)
        self.st.control(self.rid,'delete','不发送标题')
        with self.assertRaises(DeskError):
            self.request(*mids[:3])
