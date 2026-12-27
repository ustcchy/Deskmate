"""Disposable Antigravity desktop data and a Gemini wire-protocol double."""
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import gemini_recall
import clients
from desktop import dispatch
from store import Store, DeskError


FAKE_AGY=r'''
import json, sys, uuid
sid=sys.argv[sys.argv.index('--conversation')+1] if '--conversation' in sys.argv else str(uuid.uuid4())
for raw in sys.stdin:
    prompt=json.loads(raw)['message']['content']
    ctx=json.loads(prompt.split('\n')[-1])
    attached=ctx.get('antigravityMemory',{})
    assert 'antigravityMemory' not in str(ctx['public'])
    assert 'PRIVATE_OTHER' not in prompt
    assert 'read_codex_memory' not in prompt and 'read_codex_history' not in prompt
    status='knowledge' if 'KNOWLEDGE_ONLY' in str(attached) else 'empty'
    if '七色' in str(attached):status+='+match'
    print(json.dumps(dict(event='result',conversation_id=sid,
                          result=dict(status='SUCCESS',response=status))),flush=True)
'''


class GeminiMemory(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.app=self.root/'.gemini/antigravity'
        self.app.mkdir(parents=True)
        for p in [patch('gemini_recall.APP_HOME',self.app),patch('clients.system_proxy',return_value={}),
                  patch('agents.system_proxy',return_value={}),
                  patch('clients.gemini_command',return_value=[sys.executable,'-I','-u','-c',FAKE_AGY])]:
            p.start()
            self.addCleanup(p.stop)
        self.s=Store(self.root/'desk')
        self.models={r:[dict(name=r,model=r,levels=['low'])] for r in ('codex','gemini')}
        self.profiles={r:dict(model=r,effort='low') for r in self.models}
        self.room=self.call('create',profiles=self.profiles,title='fixture',peer_mode='off',policy={'mode':'room'})['room']

    def call(self,action,**kw):
        return dispatch(self.s,dict(action=action,room=getattr(self,'room',''),**kw),models=self.models)

    def fixture(self):
        notes=self.app/'knowledge/collection'
        notes.mkdir(parents=True)
        (notes/'metadata.json').write_text(json.dumps(dict(title='样例',summary='KNOWLEDGE_ONLY',source='PRIVATE_OTHER')))
        (notes/'artifacts').mkdir()
        (notes/'artifacts/item.md').write_text('彩虹计划以七色为主。')
        (self.app/'conversation_summaries.db').write_bytes(b'PRIVATE_OTHER')
        (self.app/'history.md').write_text('彩虹计划 PRIVATE_OTHER')

    @staticmethod
    def data(enabled=True,q='@gemini 还记得上次的彩虹计划吗？',role='gemini'):
        return dict(role=role,question=None,gemini_memory=enabled,context=dict(public=[dict(sender='me',body=q)]))

    def test_global_new_room_override_and_legacy_settings(self):
        self.assertEqual(self.call('sync')['defaults']['gemini_memory'],False)
        config=dict(profiles=self.profiles,recipient='both',future=0,theme='system',search=False,commands=False)
        self.call('preferences',**config,codex_memory=True,gemini_memory=True)
        self.call('preferences',**config,codex_memory=True)
        self.s=Store(self.s.root)
        self.assertEqual(self.call('sync')['defaults']['gemini_memory'],True)
        self.call('send',body='@all test')
        for who in self.profiles:
            job=self.s.claim(who)
            self.assertEqual(job['codex_memory'],who=='codex')
            self.assertEqual(job['gemini_memory'],who=='gemini')
            self.s.finish(job,'ok')
        self.room=self.call('create',profiles=self.profiles,title='override',body='@gemini hi',
                            gemini_memory=False)['room']
        job=self.s.claim('gemini')
        self.assertEqual(job['gemini_memory'],False)
        self.s.finish(job,'off')
        self.call('gemini_memory',value=None)
        self.call('aside',who='gemini',body='next')
        self.assertEqual(self.s.claim('gemini')['gemini_memory'],True)
        for bad in ('on','all','../',1):
            with self.assertRaises(DeskError):self.call('gemini_memory',value=bad)
            with self.assertRaises(DeskError):self.call('preferences',**config,gemini_memory=bad)
            with self.assertRaises(DeskError):self.call('create',title='bad',profiles=self.profiles,gemini_memory=bad)

    def test_empty_missing_or_invalid_source_keeps_question_usable(self):
        with patch('gemini_recall.APP_HOME',self.root/'absent'):
            self.assertIn('不可用',gemini_recall.context(self.data())[1])
        root=self.app/'knowledge'
        root.mkdir()
        (root/'.lock').touch()
        (root/'metadata.json').write_text('{')
        data,note=gemini_recall.context(self.data())
        self.assertFalse(data)
        self.assertIn('暂无',note)
        with patch('gemini_recall._knowledge',side_effect=OSError):
            self.assertIn('不可用',gemini_recall.context(self.data())[1])

    def test_no_read_when_off_or_codex(self):
        with patch('gemini_recall._knowledge',return_value=[]) as kb:
            self.assertEqual(gemini_recall.context(self.data(False)),([],None))
            self.assertEqual(gemini_recall.context(self.data(role='codex')),([],None))
            kb.assert_not_called()
            gemini_recall.context(self.data())
            kb.assert_called_once()

    def test_linked_knowledge_root_is_unavailable(self):
        outside=self.root/'outside'
        outside.mkdir()
        (outside/'summary.md').write_text('PRIVATE_OTHER')
        (self.app/'knowledge').symlink_to(outside,target_is_directory=True)
        items,note=gemini_recall.context(self.data())
        self.assertFalse(items)
        self.assertIn('不可用',note)

    def test_only_supported_knowledge_and_no_links_or_secrets(self):
        self.fixture()
        notes=self.app/'knowledge/collection'
        hidden=self.root/'hidden.md'
        hidden.write_text('彩虹计划 PRIVATE_OTHER')
        (notes/'link.md').symlink_to(hidden)
        (notes/'outside').symlink_to(self.root,target_is_directory=True)
        (notes/'secret.md').write_text('彩虹计划 PASSWORD=PRIVATE_OTHER')
        (notes/'bad.md').write_bytes(b'\xff')
        (notes/'other.txt').write_text('PRIVATE_OTHER')
        data,note=gemini_recall.context(self.data())
        self.assertIn('七色',str(data))
        self.assertIn('KNOWLEDGE_ONLY',str(data))
        self.assertEqual(len(data),2)
        self.assertNotIn('PRIVATE_OTHER',str(data))
        self.assertIn('2 条',note)
        self.assertNotIn('七色',note)
        self.assertNotIn('七色',str(gemini_recall.context(self.data(q='完全无关'))[0]))
        self.assertEqual((self.app/'conversation_summaries.db').read_bytes(),b'PRIVATE_OTHER')

    def test_only_direct_user_text_selects_knowledge_excerpts(self):
        self.fixture()
        job=self.data()
        job['context']['public'][-1]['sender']='codex'
        job['context']['codexReference']={'body':'彩虹计划'}
        self.assertNotIn('七色',str(gemini_recall.context(job)[0]))
        job['context']['mentions']=[dict(sender='me',body='@gemini 彩虹计划')]
        self.assertIn('七色',str(gemini_recall.context(job)[0]))
        job['question']='无关话题'
        self.assertNotIn('七色',str(gemini_recall.context(job)[0]))
        job['question']='我们上次彩虹计划聊了什么？'
        self.assertIn('七色',str(gemini_recall.context(job)[0]))

    def test_merged_question_selects_memory_even_when_a_peer_speaks_last(self):
        self.fixture()
        job=self.data()
        posts=job['context']['public']
        posts[-1]['requested']=True
        posts.append(dict(sender='codex',body='我先补充一句'))
        self.assertIn('七色',str(gemini_recall.context(job)[0]))
        posts[-1]['body']='彩虹计划'
        posts[0]['body']='其他话题'
        self.assertNotIn('七色',str(gemini_recall.context(job)[0]))

    def test_study_uses_authorized_topic_even_when_not_first_speaker(self):
        self.fixture()
        job=self.data()
        job['peer']='study'
        job['context']['public'][-1]['sender']='codex'
        job['study']=dict(topic='无关主题',agenda=['彩虹计划'],focus='彩虹计划')
        self.assertNotIn('七色',str(gemini_recall.context(job)[0]))
        job['study']['topic']='彩虹计划'
        self.assertIn('七色',str(gemini_recall.context(job)[0]))
        job['gemini_memory']=False
        self.assertEqual(gemini_recall.context(job)[0],[])

    def test_context_bound_and_refresh(self):
        self.fixture()
        folder=self.app/'knowledge/collection'
        for n in range(12):
            (folder/(str(n)+'.md')).write_text('rainbow '+str(n)+'x'*2400)
        data,note=gemini_recall.context(self.data(q='@gemini please remember Rainbow'))
        self.assertEqual(len(data),8)
        self.assertTrue(all('rainbow' in item and len(item)<=960 for item in data))
        (folder/'summary.md').write_text('刷新摘要')
        self.assertIn('刷新摘要',gemini_recall.context(self.data(q='你好'))[0])

    def test_mode_change_does_not_interject_into_privileged_session(self):
        self.call('gemini_memory',value=True)
        self.call('send',body='@gemini one')
        first=self.s.claim('gemini')
        self.s.record_session(first,str(uuid.uuid4()),{})
        self.call('gemini_memory',value=False)
        self.call('send',body='@gemini two')
        self.assertFalse(self.s.pending_mentions(first))
        self.s.finish(first,'done')
        second=self.s.claim('gemini')
        self.assertNotIn('continuing',clients.incremental(second,second['previous']))
        with self.assertRaises(DeskError):self.s.record_session(second,second['previous']['native'],{})

    def test_empty_then_populated_private_session_and_independent_group(self):
        pool=clients.Clients(self.s)
        self.addCleanup(pool.close)
        def ask(side=True):
            if side:
                self.call('aside',who='gemini',body='彩虹计划')
            else:
                self.call('send',body='@gemini 彩虹计划')
            job=self.s.claim('gemini')
            summary,body=pool.generate(job,lambda *a:self.s.progress(job,*a),threading.Event())
            self.s.finish(job,body,summary)
            return body,pool.sessions[clients.session_key(job)].native
        self.call('gemini_memory',value=True)
        body,side=ask()
        self.assertEqual(body,'empty')
        self.assertIn('暂无可用记忆',str(self.call('sync')))
        self.fixture()
        self.assertEqual(ask(),('knowledge+match',side))
        body,group=ask(False)
        self.assertEqual(body,'knowledge+match')
        self.assertNotEqual(group,side)
        self.call('gemini_memory',value=False)
        for private,previous in ((False,group),(True,side)):
            body,native=ask(private)
            self.assertEqual(body,'empty')
            self.assertNotEqual(native,previous)

    def test_gemini_pipe_reuse_restart_and_revocation(self):
        self.fixture()
        def ask(mode):
            self.call('gemini_memory',value=mode)
            self.call('send',body='@gemini 彩虹计划')
            job=self.s.claim('gemini')
            pool=clients.Clients(self.s)
            try:
                summary,body=pool.generate(job,lambda *a:self.s.progress(job,*a),threading.Event())
                native=pool.sessions[clients.session_key(job)].native
                self.s.finish(job,body,summary)
                return body,native
            finally:
                pool.close()
        value,one=ask(True)
        self.assertEqual(value,'knowledge+match')
        self.call('codex_memory',value=True)
        self.assertEqual(ask(True),(value,one))
        value,two=ask(False)
        self.assertEqual(value,'empty')
        self.assertNotEqual(one,two)
        state=str(self.call('sync'))
        self.assertIn('已载入 2 条 Antigravity 记忆',state)
        self.assertNotIn('七色',state)
        self.assertNotIn('KNOWLEDGE_ONLY',state)
        self.call('send',body='@codex test')
        peer=self.s.claim('codex')
        self.assertFalse(peer['gemini_memory'])
        self.assertNotIn('antigravityMemory',str(peer['context']))
