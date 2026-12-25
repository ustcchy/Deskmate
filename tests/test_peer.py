"""Bidirectional public replies using only synthetic messages and simulated model results."""
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import agents
from clients import incremental,session_key
from desktop import dispatch
from store import DeskError,Store,PEER_LIMIT
from turns import Runner

PROFILES={role:dict(name=role,model=role,effort='low') for role in ('gemini','codex')}


class PeerChat(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.st=Store(Path(tmp.name))
        self.room,_=self.st.create('棋局',profiles=PROFILES,policy=dict(mode='room'))
        self.runner=None

    def call(self,action,**values):
        return dispatch(self.st,dict(room=self.room,action=action,**values),self.runner)

    def snapshot(self):
        return self.st.snapshot(self.room)

    def send(self,body):
        self.call('send',body=body)

    def reply(self,who,body):
        job=self.st.claim(who)
        self.assertIsNotNone(job)
        self.st.finish(job,body)
        return job

    def run_with(self,invoke):
        self.runner=Runner(self.st,invoke=invoke)
        self.addCleanup(self.runner.close)

    def settled(self):
        until=time.monotonic()+4
        while time.monotonic()<until:
            state=self.snapshot()
            if not any(t['state'] in ('queued','running') for t in state['turns']):
                return state
            time.sleep(.015)
        self.fail('automatic dialogue did not stop')

    def test_unmentioned_move_then_direct_tag_then_quiet_no_message(self):
        calls=[]
        def invoke(job,report,stop):
            calls.append((job['role'],job['peer'],job['search'],job['commands']))
            report('收到用量','',{'usage':{'total':42}})
            return '',['X 落子在中心。轮到 Codex。','[[REPLY]]\nO 在左上，@Gemini 轮到你。',
                       '[[REPLY]]\n先暂停，请用户决定是否继续。','[[PASS]]'][len(calls)-1]
        self.run_with(invoke)
        self.send('@gemini 先走')
        state=self.settled()
        self.assertEqual(calls,[('gemini','',True,True),('codex','review',False,False),
                                ('gemini','mention',False,False),('codex','review',False,False)])
        self.assertEqual([m['sender'] for m in state['messages']],['me','gemini','codex','gemini'])
        self.assertNotIn('[[',str(state['messages']))
        last=state['turns'][-1]
        self.assertEqual(last['state'],'silent')
        self.assertIsNone(last['answer'])
        self.assertEqual(last['attempts'][0]['state'],'silent')
        self.assertEqual(last['attempts'][0]['metrics']['usage']['total'],42)
        self.assertEqual(self.snapshot()['rooms'][0]['seq'],4)

    def test_failure_is_private_and_does_not_restart(self):
        self.run_with(lambda job,*_: ('','无法确定是否需要发言' if job['peer'] else '问候'))
        self.send('@codex hello')
        state=self.settled()
        self.assertEqual(state['turns'][-1]['state'],'failed')
        self.assertEqual(len(state['messages']),2)
        self.assertNotIn('无法确定',str(state))

    def test_approval_uses_edited_text_sensitive_and_blocked_never_trigger(self):
        self.call('policy',value={'mode':'review'})
        self.send('@codex 开始')
        self.reply('codex','未公开的原稿')
        self.assertIsNone(self.st.claim('gemini'))
        mid=self.snapshot()['messages'][-1]['id']
        self.call('approve',id=mid,value='@Gemini 请接着走')
        job=self.st.claim('gemini')
        self.assertEqual(job['peer'],'mention')
        self.assertNotIn('未公开的原稿',agents.prompt(job))
        self.assertIn('请接着走',agents.prompt(job))
        self.st.finish(job,'草稿 @codex')
        self.call('block',id=self.snapshot()['messages'][-1]['id'])
        self.assertIsNone(self.st.claim('codex'))
        self.call('policy',value=dict(mode='room'))
        self.send('@gemini 新消息')
        self.reply('gemini','@codex sk-'+'TESTONLY'*4)
        self.assertEqual(self.snapshot()['messages'][-1]['status'],'pending')
        self.assertIsNone(self.st.claim('codex'))

    def test_mention_mode_ignores_self_quotes_code_and_emails(self):
        self.call('peer_mode',value='mention')
        self.send('@codex 提问')
        self.reply('codex','@codex user@gemini.example `@gemini`\n> @all\n```\n@gemini\n```')
        self.assertIsNone(self.st.claim('gemini'))
        self.assertIsNone(self.st.claim('codex'))
        self.send('@gemini 走棋')
        self.reply('gemini','轮到＠GPT了')
        self.assertEqual(self.st.claim('codex')['peer'],'mention')
        self.call('peer_mode',value='off')
        self.assertEqual(self.snapshot()['turns'][-1]['state'],'cancelled')
        self.send('@gemini 开始')
        self.reply('gemini','@codex 接话')
        self.assertIsNone(self.st.claim('codex'))

    def test_parallel_opening_frozen_then_serial_review_latest_board(self):
        self.send('@all 你们下井字棋，Gemini 先手')
        one=self.st.claim('codex')
        two=self.st.claim('gemini')
        self.assertEqual(one['context'],two['context'])
        self.st.finish(one,'@gemini 先走')
        self.assertIsNone(self.st.claim('gemini'))
        self.st.finish(two,'X 在中心')
        g=self.st.claim('gemini')
        self.assertEqual(g['context']['public'][-1]['body'],'X 在中心')
        self.assertIsNone(self.st.claim('codex'))
        self.st.finish(g,silent=True)
        c=self.st.claim('codex')
        self.assertEqual(c['context'],g['context'])
        self.st.finish(c,'O 在左上。@gemini')
        self.assertEqual(self.st.claim('gemini')['peer'],'mention')

    def test_resume_existing_board_is_explicit_and_idempotent(self):
        self.call('peer_mode',value='off')
        self.send('@gemini 到你了')
        self.reply('gemini','X 在右下，轮到 Codex 接招')
        self.call('peer_mode',value=None)
        self.st=Store(self.st.root)
        self.assertIsNone(self.st.claim('codex'))
        before=self.snapshot()['messages']
        mid=before[-1]['id']
        self.call('resume_peer',id=mid)
        with self.assertRaises(DeskError):self.call('resume_peer',id=mid)
        job=self.st.claim('codex')
        self.assertEqual(job['peer'],'resume')
        self.assertIn('X 在右下',agents.prompt(job))
        self.st.finish(job,silent=True)
        self.assertEqual(self.snapshot()['messages'],before)
        with self.assertRaises(DeskError):self.call('resume_peer',id=mid)

    def test_bound_and_manual_continue(self):
        def invoke(job,*args):
            prefix='[[REPLY]]\n' if job['peer'] else ''
            return '',prefix+'@all 接着说 '+str(job['id'])
        self.run_with(invoke)
        self.send('@codex 开始')
        state=self.settled()
        self.assertEqual(len(state['turns']),1+PEER_LIMIT)
        self.assertEqual(state['rooms'][0]['peer_count'],PEER_LIMIT)
        self.call('resume_peer',id=state['messages'][-1]['id'])
        self.assertEqual(len(self.settled()['turns']),1+2*PEER_LIMIT)

    def test_side_and_manual_mcp_never_wake_peer(self):
        self.call('aside',who='codex',body='不公开 @gemini')
        self.reply('codex','私聊 @gemini')
        self.st.send(self.room,'codex','原窗口 @gemini','both')
        self.assertIsNone(self.st.claim('gemini'))
        self.send('@codex 提问')
        self.reply('codex','公开回答')
        self.assertNotIn('不公开',agents.prompt(self.st.claim('gemini')))

    def test_intervention_interrupts_running_check_and_late_results(self):
        started=threading.Event()
        interrupted=threading.Event()
        def invoke(job,report,stop):
            if job['peer']:
                started.set()
                if stop.wait(2):
                    interrupted.set()
                return '','[[REPLY]]\n过期回复'
            return '','继续'
        self.run_with(invoke)
        self.send('@codex 问题')
        self.assertTrue(started.wait(2))
        self.send('@codex 新话题')
        self.assertTrue(interrupted.wait(1))
        self.call('peer_mode',value='off')
        self.assertNotIn('过期回复',str(self.settled()['messages']))

    def test_late_original_and_cancelled_review_never_reopen_chain(self):
        self.send('@gemini 问题一')
        old=self.st.claim('gemini')
        self.send('@codex 新问题')
        self.st.finish(old,'@codex 过期邀请')
        self.reply('codex','@gemini 新邀请')
        self.assertIsNone(self.st.claim('codex'))
        job=self.st.claim('gemini')
        self.call('archive',value=True)
        self.st.finish(job,'不应出现')
        self.assertNotIn('不应出现',str(self.snapshot()))
        self.assertIsNone(self.st.claim('codex'))

    def test_no_tool_context_and_reuse_after_silence(self):
        self.send('@codex 开始')
        normal=self.reply('codex','第一次')
        g=self.st.claim('gemini')
        self.st.finish(g,silent=True)
        self.send('@codex 再来')
        self.reply('codex','第二次')
        current=self.st.claim('gemini')
        self.assertNotEqual(session_key(dict(normal,role='gemini')),session_key(current))
        carried=incremental(current,g)
        self.assertTrue(carried['continuing'])
        self.assertEqual([m['body'] for m in carried['context']['public']],['@codex 再来','第二次'])
        self.assertFalse(current['search'] or current['commands'])

    def test_protocol_never_publishes_marker_or_partial_decision(self):
        self.assertIsNone(agents.peer_answer(' [[PASS]] '))
        self.assertEqual(agents.peer_answer('[[REPLY]]\r\n@codex 请答'),'@codex 请答')
        for s in ['','没关系','[[PASS]]\n说明','[[REPLY]]','[[REPLY]]\n[[PASS]]']:
            with self.assertRaises(DeskError):agents.peer_answer(s)

if __name__=='__main__':
    unittest.main()
