"""3.0 settings and delivery tests. All messages and model clients are synthetic."""
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import agents
from desktop import dispatch
from store import DeskError,MAX_BODY,PEER,PEER_LIMIT,Store
from turns import Runner

PROFILES={r:dict(name=r,model=r,effort='low') for r in PEER}
MODELS={r:[dict(name=r,model=r,levels=['low'])] for r in PEER}

class DialogueCase(unittest.TestCase):
    def setUp(self):
        root=tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.st=Store(Path(root.name))
        self.room,_=self.st.create('新讨论',profiles=PROFILES,policy=dict(mode='room'))
        self.runner=None

    def call(self,action,**kw):
        return dispatch(self.st,dict(action=action,room=self.room,**kw),self.runner,MODELS)

    def preferences(self,future=0,**kw):
        self.call('preferences',profiles=PROFILES,recipient='both',theme='system',future=future,
                  commands=False,search=False,**kw)

    def state(self):
        return self.st.snapshot(self.room)


class PureDialogue(DialogueCase):
    def test_inheritance_persistence_and_validation(self):
        prefs=self.state()['defaults']
        self.assertIs(prefs['pure_mode'],True)
        self.assertEqual(prefs['peer_limit'],12)
        self.preferences(pure_mode=False,peer_limit=0)
        self.preferences()  # Older requests must not erase either setting.
        self.st=Store(self.st.root)
        self.assertIs(self.state()['defaults']['pure_mode'],False)
        self.assertEqual(self.state()['defaults']['peer_limit'],0)
        self.call('send',body='@codex 普通')
        job=self.st.claim('codex')
        self.assertFalse(job['pure_mode'])
        self.assertIn('16000',agents.prompt(job))
        self.st.finish(job,'答复')
        self.call('pure_mode',value=True)
        self.call('peer_limit',value=12)
        peer=self.st.claim('gemini')
        self.assertTrue(peer['pure_mode'])
        self.assertIn('禁止联网',agents.prompt(peer))
        self.assertIn('禁止命令',agents.prompt(peer))
        self.st.finish(peer,silent=True)
        self.call('pure_mode',value=None)
        self.call('peer_limit',value=None)
        for key in ('pure_mode','peer_limit'):
            self.assertIsNone(self.state()['rooms'][0][key])
        rid=self.call('create',title='单独设置',profiles=PROFILES,pure_mode=True,peer_limit=12)['room']
        room=next(r for r in self.state()['rooms'] if r['id']==rid)
        self.assertEqual((room['pure_mode'],room['peer_limit']),(1,12))
        for key,value in [('pure_mode',1),('pure_mode','no'),('peer_limit',False),
                          ('peer_limit',-1),('peer_limit',100000),('peer_limit','0')]:
            with self.subTest(key=key,value=value):
                with self.assertRaises(DeskError):
                    self.preferences(**{key:value})
                with self.assertRaises(DeskError):
                    self.call(key,value=value)
                with self.assertRaises(DeskError):
                    self.call('create',title='无效',profiles=PROFILES,**{key:value})

    def test_always_publish_unlimited_mixed_handoffs_and_silence_after_restart(self):
        self.preferences(future=-1,peer_mode='auto',peer_limit=0)
        self.st=Store(self.st.root)
        self.room=self.call('create',title='自动讨论',profiles=PROFILES,policy={'mode':'default'})['room']
        calls=[]
        def invoke(job,*_):
            calls.append((job['role'],job['peer'],agents.prompt(job).splitlines()[0]))
            if len(calls)>26:
                return '','[[PASS]]'
            if len(calls)%2==0:
                return '','这一步已完成。'
            return '','@'+PEER[job['role']]+' 轮到你'
        self.runner=Runner(self.st,invoke=invoke)
        self.addCleanup(self.runner.close)
        self.call('send',body='@codex 开始')
        end=time.monotonic()+8
        while time.monotonic()<end:
            state=self.state()
            if not any(t['state'] in ('queued','running') for t in state['turns']):
                break
            time.sleep(.015)
        self.assertEqual(len(calls),27)
        self.assertEqual([kind for _,kind,_ in calls],['']+['mention','review']*13)
        for role,kind,prefix in calls:
            self.assertIn('@'+PEER[role],prefix)
            self.assertEqual('[[PASS]]' in prefix,kind=='review')
            self.assertNotRegex(prefix,r'摘要|16000|优先用中文|\[\[REPLY\]\]')
        room=next(r for r in state['rooms'] if r['id']==self.room)
        self.assertEqual(room['peer_count'],26)
        self.assertEqual(room['policy'],'inherited')
        self.assertEqual(state['turns'][-1]['state'],'silent')
        self.assertEqual(len(state['messages']),27)
        self.assertTrue(all(m['status']=='sent' for m in state['messages']))
        self.assertNotIn('[[',str(state['messages']))
        self.assertEqual(state['future'],-1)
        another=self.call('create',title='下个讨论',profiles=PROFILES,policy={'mode':'default'})['room']
        self.assertEqual(next(r for r in self.state()['rooms'] if r['id']==another)['policy'],'inherited')

    def test_opt_in_at_cap_then_pause_discards_late_answer(self):
        self.call('send',body='@codex 开始')
        who='codex'
        def exchange(n):
            nonlocal who
            for _ in range(n):
                job=self.st.claim(who)
                self.assertIsNotNone(job)
                who=PEER[who]
                self.st.finish(job,'@'+who+' 继续')
        exchange(PEER_LIMIT+1)
        self.assertIsNone(self.st.claim(who))
        self.call('peer_limit',value=0)
        self.assertIsNone(self.st.claim(who))
        self.call('resume_peer',id=self.state()['messages'][-1]['id'])
        exchange(PEER_LIMIT+2)
        active=self.st.claim(who)
        self.assertEqual(active['peer'],'mention')
        self.call('pause',value=True)
        self.st.finish(active,'迟到的消息')
        self.assertEqual(self.state()['turns'][-1]['state'],'cancelled')
        self.assertNotIn('迟到的消息',str(self.state()['messages']))
        self.assertIsNone(self.st.claim(PEER[who]))

    def test_mention_cannot_silently_pass_or_start_billed_retries(self):
        self.call('peer_limit',value=0)
        self.call('send',body='@gemini 先走')
        self.st.finish(self.st.claim('gemini'),'@codex 轮到你')
        self.st.finish(self.st.claim('codex'),silent=True)
        turn=self.state()['turns'][-1]
        self.assertEqual(turn['state'],'failed')
        self.assertIn('手动重试',turn['error'])
        self.assertIsNone(self.st.claim('codex'))
        self.assertIsNone(self.st.claim('gemini'))

    def test_long_public_answer_and_review_keep_original_attempt_mode(self):
        self.call('policy',value=dict(mode='review'))
        self.call('send',body='@codex 题目')
        job=self.st.claim('codex')
        self.call('pure_mode',value=False)
        body='摘要：这是正文\n\n    '+('文'*35000)+'\n@gemini 继续\n'
        self.assertEqual(agents.split_answer(body,True),('',body))
        self.st.finish(job,body)
        pending=self.state()['messages'][-1]
        self.assertEqual((pending['status'],pending['body']),('pending',body))
        self.assertIsNone(self.st.claim('gemini'))
        edited=body.replace('这是正文','已核对')
        self.call('approve',id=pending['id'],value=edited)
        peer=self.st.claim('gemini')
        self.assertEqual([m['body'] for m in peer['context']['public']],['@codex 题目',edited])
        self.assertFalse(peer['pure_mode'])
        with self.assertRaises(DeskError):
            self.st.finish(peer,'文'*(MAX_BODY+1))

    def test_private_answer_and_mentions(self):
        self.call('aside',who='gemini',body='单独讨论')
        job=self.st.claim('gemini')
        self.assertNotRegex(agents.prompt(job),r'摘要|16000|@codex|\[\[')
        body='摘要：原文\n@codex '+('字'*66000)
        self.st.finish(job,body)
        self.assertEqual(self.state()['turns'][-1]['reply'],body)
        self.assertIsNone(self.st.claim('codex'))
        self.call('aside',who='gemini',body='接着说')
        self.assertEqual(self.st.claim('gemini')['context']['private'][0]['reply'],body)
        steering=agents.mention_text([dict(sender='me',body='@codex 补充')],True,True)
        self.assertNotRegex(steering,r'摘要|格式|\[\[')
        self.assertIn('@codex 补充',steering)
        self.assertEqual(agents.peer_answer('[[REPLY]]\n'+body,True),body)
        with self.assertRaises(DeskError):
            agents.peer_answer('[[PASS]]\n无法确认',True)
