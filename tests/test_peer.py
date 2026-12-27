"""Bidirectional public replies using only synthetic messages and simulated model results."""
import sqlite3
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
        self.room,_=self.st.create('棋局',profiles=PROFILES,policy=dict(mode='room'),pure_mode=False)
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
        self.assertEqual(calls,[('gemini','',True,True),('codex','review',True,True),
                                ('gemini','mention',True,True),('codex','review',True,True)])
        self.assertEqual([m['sender'] for m in state['messages']],['me','gemini','codex','gemini'])
        self.assertNotIn('[[',str(state['messages']))
        last=state['turns'][-1]
        self.assertEqual(last['state'],'silent')
        self.assertIsNone(last['answer'])
        self.assertEqual(last['attempts'][0]['state'],'silent')
        self.assertEqual(last['attempts'][0]['metrics']['usage']['total'],42)
        self.assertEqual(self.snapshot()['rooms'][0]['seq'],4)

    def test_busy_store_during_claim_and_publication_never_replays_model_request(self):
        self.call('peer_mode',value='off')
        claim,finish=self.st.claim,self.st.finish
        calls=[]
        def delayed_claim(role,checked=None,room=None,private=None):
            if role=='codex':
                self.st.claim=claim
                raise sqlite3.OperationalError('database is locked')
            return claim(role,checked,room,private)
        def delayed_finish(*args,**kwargs):
            self.st.finish=finish
            raise sqlite3.OperationalError('database is busy')
        self.st.claim=delayed_claim
        self.st.finish=delayed_finish
        def invoke(job,report,stop):
            calls.append(job['id'])
            return '','已完成'
        self.run_with(invoke)
        for text in ('@codex 原问题','@codex 后续'):
            self.send(text)
            state=self.settled()
        self.assertEqual(calls,[t['id'] for t in state['turns']])
        self.assertEqual([t['state'] for t in state['turns']],['done','done'])
        self.assertEqual([len(t['attempts']) for t in state['turns']],[1,1])

    def test_local_queue_fault_recovers_without_another_send_or_model_replay(self):
        self.call('peer_mode',value='off')
        claim,finish=self.st.claim,self.st.finish
        calls=[]
        failed=threading.Event()
        def fail_once(*args,**kw):
            self.st.claim=claim
            failed.set()
            raise RuntimeError('private exception')
        def commit_then_lose_ack(*args,**kw):
            self.st.finish=finish
            finish(*args,**kw)
            raise RuntimeError('lost commit ack')
        def invoke(job,report,stop):
            calls.append(job['id'])
            return '','只回复一次'
        self.st.claim=fail_once
        self.st.finish=commit_then_lose_ack
        self.run_with(invoke)
        self.send('@codex 问题')
        self.assertTrue(failed.wait(1))
        data=self.settled()
        self.assertEqual(len(data['messages']),2)
        self.send('@codex 继续')
        data=self.settled()
        self.assertEqual(calls,[t['id'] for t in data['turns']])
        self.assertEqual(len(data['messages']),4)
        self.assertNotIn('private exception',str(data))

    def test_delayed_codex_reads_user_and_gemini_in_one_call(self):
        self.call('stops',value={'peer_limit':1,'quota_stops':{'codex:any':50}})
        self.send('@all 一个问题')
        self.reply('gemini','一个想法')
        self.assertEqual(len(self.snapshot()['turns']),2)
        self.assertEqual(self.snapshot()['rooms'][0]['peer_count'],0)
        self.send('@codex 再补一句')
        job=self.st.claim('codex')
        self.assertEqual(job['peer'],'')
        self.assertNotIn('preflight',job)
        self.assertEqual([m['body'] for m in job['context']['public']],['@all 一个问题','一个想法','@codex 再补一句'])
        self.assertEqual(agents.prompt(job).count('一个想法'),1)
        self.st.finish(job,'一起回复')
        self.assertIsNone(self.st.claim('codex'))
        self.assertEqual(len([t for t in self.snapshot()['turns'] if t['role']=='codex']),1)

    def test_sending_while_cli_starts_merges_before_first_prompt(self):
        self.send('@all 问题')
        c,g=self.st.claim('codex'),self.st.claim('gemini')
        self.send('第一个补充')
        self.send('@all 第二个补充')
        for job in (c,g):
            ready=self.st.before_prompt(job)
            self.assertEqual([m['body'] for m in ready['context']['public'] if m.get('requested')],
                             ['@all 问题','第一个补充','@all 第二个补充'])
            self.assertEqual(ready['upto'],3)
            self.assertFalse(self.st.pending_mentions(job))
        for turn in self.snapshot()['turns']:
            self.assertEqual([m['delivery'] for m in turn['mentions']],['merged','merged'])

    def test_queued_review_becomes_one_required_reply(self):
        self.send('@gemini 先说')
        self.reply('gemini','最初的建议')
        queued=self.snapshot()['turns'][-1]
        self.assertEqual(queued['peer'],'review')
        self.send('@codex 我请你详细回答')
        self.send('@codex 只看第二部分')
        job=self.st.claim('codex')
        self.assertEqual(job['id'],queued['id'])
        self.assertEqual(job['peer'],'')
        self.assertEqual(self.snapshot()['rooms'][0]['peer_count'],0)
        self.assertEqual([m['body'] for m in job['context']['public'] if m.get('requested')],
                         ['@codex 我请你详细回答','@codex 只看第二部分'])
        self.assertEqual(len(self.snapshot()['turns']),2)

    def test_long_pending_burst_does_not_drop_early_requests(self):
        self.call('recipient',value='codex')
        texts=[str(i)+'内容'*370 for i in range(53)]
        for text in texts:
            self.send(text)
        job=self.st.claim('codex')
        self.assertEqual([m['body'] for m in job['context']['public']],texts)
        self.assertEqual(len(self.snapshot()['turns']),1)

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

    def test_parallel_start_then_ordinary_peer_message_joins_current_reply(self):
        self.send('@all 你们下井字棋，Gemini 先手')
        one=self.st.claim('codex')
        two=self.st.claim('gemini')
        self.assertEqual(one['context'],two['context'])
        self.st.finish(one,'请先手开始。')
        updates=self.st.pending_mentions(two)
        self.assertEqual([m['body'] for m in updates],['请先手开始。'])
        self.assertIsNone(self.st.claim('gemini'))
        self.st.accept_mentions(two,updates,'steer')
        self.st.finish(two,'X 在中心')
        self.assertIsNone(self.st.claim('gemini'))
        c=self.st.claim('codex')
        self.assertEqual(c['context']['public'][-1]['body'],'X 在中心')
        self.assertEqual(c['peer'],'review')
        self.st.finish(c,'O 在左上。@gemini')
        self.assertEqual(self.st.claim('gemini')['peer'],'mention')

    def test_explicit_mention_in_parallel_opening_preserves_both_answers(self):
        self.send('@all 你们下井字棋，Gemini 先手')
        c=self.st.claim('codex')
        g=self.st.claim('gemini')
        self.st.finish(c,'@gemini 先走')
        self.assertEqual([m['body'] for m in self.st.pending_mentions(g)],['@gemini 先走'])
        self.assertIsNone(self.st.claim('gemini'))
        self.st.finish(g,'尚未收到点名的旧答复')
        resumed=self.st.claim('gemini')
        self.assertNotEqual(g['id'],resumed['id'])
        self.assertEqual(resumed['peer'],'mention')
        self.assertNotEqual(g['attempt'],resumed['attempt'])
        self.assertEqual(resumed['context']['mentions'],[dict(sender='codex',body='@gemini 先走')])
        self.st.finish(g,'旧答复迟到')
        self.st.finish(resumed,'X 落中心')
        self.assertEqual([m['body'] for m in self.snapshot()['messages']],
                         ['@all 你们下井字棋，Gemini 先手','@gemini 先走','尚未收到点名的旧答复','X 落中心'])
        self.assertIsNone(self.st.claim('gemini'))

    def test_mentions_use_only_approved_final_text_and_respect_peer_mode(self):
        for mode in ('mention','off','auto'):
            self.call('peer_mode',value=mode)
            self.call('policy',value=dict(mode='review'))
            self.send('@all 做计划')
            job=self.st.claim('codex')
            self.reply('gemini','@codex 未审核原文')
            mid=self.snapshot()['messages'][-1]['id']
            self.assertFalse(self.st.pending_mentions(job))
            if mode=='auto':
                self.call('block',id=mid)
            else:
                self.call('approve',id=mid,value='@gpt 编辑后')
            updates=self.st.pending_mentions(job)
            if mode=='mention':
                self.assertEqual(updates,[dict(id=mid,sender='gemini',body='@gpt 编辑后')])
                self.st.accept_mentions(job,updates,'steer')
            else:
                self.assertFalse(updates)
            self.st.finish(job,'最终')
            self.call('block',id=self.snapshot()['messages'][-1]['id'])

    def test_steering_targets_only_active_group_and_is_idempotent(self):
        self.call('peer_mode',value='off')
        self.send('@codex 原问题')
        c=self.st.claim('codex')
        self.call('aside',who='gemini',body='侧边消息')
        g=self.st.claim('gemini')
        other=self.st.create('第二个房间',profiles=PROFILES)[0]
        self.st.send(other,'me','@codex 别处',None,trigger=True)
        for _ in range(2):
            self.call('send',body='@all 新条件',nonce='only-once')
        self.assertFalse(self.st.pending_mentions(g))
        updates=self.st.pending_mentions(c)
        self.assertEqual([m['body'] for m in updates],['@all 新条件'])
        self.st.accept_mentions(c,updates,'steer')
        self.st.finish(g,'私聊回答')
        self.st.finish(c,'合并回答')
        self.call('send',body='@all 新条件',nonce='only-once')
        self.assertEqual(len(self.snapshot()['turns']),3)
        self.assertEqual(self.st.claim('codex')['room'],other)
        public=self.st.claim('gemini')
        self.assertIsNone(public['question'])
        self.assertNotIn('侧边消息',str(public['context']))

    def test_plain_and_mentioned_messages_steer_together_without_spending_rounds(self):
        self.call('peer_mode',value='off')
        self.call('policy',value=dict(mode='rounds',amount=3))
        self.send('@codex 原问题')
        job=self.st.claim('codex')
        self.send('＠GPT 第一条')
        self.send('@Codex 第二条')
        self.assertEqual(self.snapshot()['rooms'][0]['rounds'],2)
        self.call('recipient',value='codex')
        self.send('普通后续问题')
        self.send('> @codex 引文\n并非点名')
        additions=self.st.pending_mentions(job)
        self.assertEqual([m['body'] for m in additions],
                         ['＠GPT 第一条','@Codex 第二条','普通后续问题','> @codex 引文\n并非点名'])
        self.st.accept_mentions(job,additions,'steer')
        self.st.finish(job,'处理完成')
        self.assertEqual(self.snapshot()['messages'][-1]['status'],'sent')
        self.assertEqual([t['state'] for t in self.snapshot()['turns']],['done'])
        self.assertEqual(self.snapshot()['rooms'][0]['rounds'],2)

    def test_user_mention_promotes_a_review_and_stop_prevents_restart(self):
        self.send('@gemini 开始')
        self.reply('gemini','第一步')
        review=self.st.claim('codex')
        self.assertEqual(review['peer'],'review')
        self.send('@codex 补充条件')
        self.assertTrue(self.st.still_running(review))
        self.st.accept_mentions(review,self.st.pending_mentions(review),'steer')
        self.st.finish(review,silent=True)
        new=self.st.claim('codex')
        self.assertEqual(new['peer'],'')
        self.assertIn('补充条件',agents.prompt(new))
        self.send('@gpt 另一条')
        self.call('cancel',id=new['id'])
        self.st.finish(new,'迟到')
        self.assertIsNone(self.st.claim('codex'))
        self.assertNotIn('迟到',str(self.snapshot()))

    def test_all_steers_both_active_roles_but_keeps_ordinary_messages_in_order(self):
        self.call('peer_mode',value='off')
        self.send('@all 开始')
        jobs=[self.st.claim(role) for role in PROFILES]
        self.send('普通排队问题')
        self.send('@all 加一条限制')
        for job in jobs:
            additions=self.st.pending_mentions(job)
            self.assertEqual([m['body'] for m in additions],['普通排队问题','@all 加一条限制'])
            self.st.accept_mentions(job,additions,'steer')
            self.st.finish(job,'合并回答')
            self.assertIsNone(self.st.claim(job['role']))
        self.assertEqual(len(self.snapshot()['turns']),2)

    def test_parallel_supplements_preserve_drafts_and_only_send_unconfirmed_text_once(self):
        self.call('policy',value=dict(mode='review'))
        self.send('@all 原问题')
        codex,gemini=[self.st.claim(who) for who in ('codex','gemini')]
        self.send('@all 第一条')
        self.st.accept_mentions(codex,self.st.pending_mentions(codex),'steer')
        self.send('@all 第二条')
        unconfirmed=self.st.pending_mentions(codex)
        # A later message can be posted before the first RPC receives a rejection.
        self.send('@all 第三条')
        self.st.accept_mentions(codex,unconfirmed,'waiting')
        self.assertEqual(self.st.pending_mentions(codex),[])
        self.send('@all 第四条')
        self.assertEqual(self.st.pending_mentions(codex),[])
        self.st.finish(codex,'私有原稿 C')
        self.st.finish(gemini,'私有原稿 G')
        drafts=self.snapshot()['messages'][-2:]
        self.assertEqual([m['status'] for m in drafts],['pending','pending'])
        for job,start in ((codex,1),(gemini,0)):
            follow=self.st.claim(job['role'])
            self.assertEqual(follow['context']['original']['body'],'@all 原问题')
            self.assertTrue(follow['context']['followup'])
            self.assertEqual([m['body'] for m in follow['context']['mentions']],
                             ['@all 第'+number+'条' for number in '一二三四'[start:]])
            self.assertNotIn('私有原稿',agents.prompt(follow))
            self.assertNotIn('@all 第二条',str(follow['context']['public']))
            self.st.finish(follow,'补充答复')
        for draft in drafts:
            self.call('approve',id=draft['id'],value='过时的邀请 @all')
        self.assertEqual([t['state'] for t in self.snapshot()['turns']],['done']*4)
        self.assertEqual(len([m for m in self.snapshot()['messages'] if m['status']=='pending']),2)
        self.assertIsNone(self.st.claim('codex'))
        self.assertIsNone(self.st.claim('gemini'))

    def test_unconfirmed_prompt_survives_explicit_steer_failure_and_prior_answer_error(self):
        self.send('@codex 整理')
        job=self.st.claim('codex')
        self.send('@codex 补充一个例子')
        self.st.accept_mentions(job,self.st.pending_mentions(job),'waiting')
        self.st.finish(job,error='原回复失败')
        later=self.st.claim('codex')
        self.assertEqual(later['context']['mentions'],[dict(sender='me',body='@codex 补充一个例子')])
        self.assertTrue(later['context']['followup'])
        self.st.finish(later,'收到补充')
        self.assertIsNone(self.st.claim('codex'))
        self.assertEqual([t['state'] for t in self.snapshot()['turns'][:2]],['failed','done'])

    def test_interrupted_application_never_replays_on_reopen(self):
        self.send('@gemini 评审')
        job=self.st.claim('gemini')
        self.send('@gemini 只看第一章')
        self.st.interrupt_turns()
        self.st=Store(self.st.root)
        self.assertIsNone(self.st.claim('gemini'))
        self.call('retry',id=job['id'])
        again=self.st.claim('gemini')
        self.assertIn('只看第一章',agents.prompt(again))
        self.assertFalse(self.st.pending_mentions(again))
        self.st.finish(again,'完成')
        self.call('delete',value='棋局')
        with self.st.db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM turn_mentions').fetchone()[0],0)
            self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())

    def test_resume_existing_board_is_explicit_and_idempotent(self):
        self.call('permissions',value=dict(search=False,commands=True))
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
        self.assertEqual((job['search'],job['commands']),(False,True))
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

    def test_intervention_keeps_running_check_but_stale_invitation_cannot_interrupt(self):
        started=threading.Event()
        release=threading.Event()
        cancelled=[]
        def invoke(job,report,stop):
            if job['peer']:
                started.set()
                release.wait(2)
                cancelled.append(stop.is_set())
                return '','[[REPLY]]\n已完成的回复 @codex'
            return '','@gemini 先来' if not started.is_set() else '新话题答复'
        self.call('peer_mode',value='mention')
        self.run_with(invoke)
        self.send('@codex 问题')
        self.assertTrue(started.wait(2))
        self.send('@codex 新话题')
        release.set()
        state=self.settled()
        self.assertEqual(cancelled,[False])
        self.assertEqual([t['state'] for t in state['turns']],['done']*3)
        self.assertFalse(any(t.get('mentions') for t in state['turns']))
        self.assertIn('已完成的回复',str(state['messages']))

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
        self.call('permissions',value=dict(search=False,commands=False))
        self.send('@codex 开始')
        normal=self.reply('codex','第一次')
        g=self.st.claim('gemini')
        self.st.finish(g,silent=True)
        self.send('@codex 再来')
        self.reply('codex','第二次')
        current=self.st.claim('gemini')
        self.assertEqual(session_key(dict(normal,role='gemini')),session_key(current))
        carried=incremental(current,g)
        self.assertTrue(carried['continuing'])
        self.assertEqual([m['body'] for m in carried['context']['public']],['@codex 再来','第二次'])
        self.assertFalse(current['search'] or current['commands'])

    def test_direct_mention_and_review_have_identical_room_permissions(self):
        for search in (True,False):
            for commands in (True,False):
                self.call('permissions',value=dict(search=search,commands=commands))
                self.send('@codex 先走')
                first=self.reply('codex','@gemini 轮到你')
                second=self.reply('gemini','我走左上角')
                third=self.st.claim('codex')
                self.assertEqual([j['peer'] for j in (first,second,third)],['','mention','review'])
                policy=agents.tool_instructions(first)
                for job in (first,second,third):
                    self.assertEqual((job['search'],job['commands']),(search,commands))
                    prompt=agents.prompt(job)
                    self.assertIn(policy,prompt)
                    self.assertEqual('需要时可用内置网页搜索' in prompt,search)
                    self.assertEqual('task-state.json' in prompt,commands)
                self.st.finish(third,silent=True)

    def test_23_retired_permission_settings_do_not_affect_upgraded_discussions(self):
        with self.st.db(True) as db:
            for table in ('rooms','preferences'):
                self.assertNotIn('peer_tools',[c[1] for c in db.execute('PRAGMA table_info('+table+')')])
                db.execute('ALTER TABLE '+table+" ADD COLUMN peer_tools TEXT DEFAULT 'none'")
            db.execute('UPDATE preferences SET search=0,commands=1')
        self.st=Store(self.st.root)
        state=self.snapshot()
        self.assertNotIn('peer_tools',state['defaults'])
        self.assertNotIn('peer_tools',state['rooms'][0])
        for local,expected in [(None,(False,True)),(True,(True,False))]:
            if local:
                self.call('permissions',value=dict(search=True,commands=False))
                with self.st.db(True) as db:
                    db.execute('UPDATE rooms SET peer_tools=NULL')
            self.send('@gemini 继续')
            first=self.reply('gemini','@codex 下一步')
            peer=self.st.claim('codex')
            for job in (first,peer):
                self.assertEqual((job['search'],job['commands']),expected)
            self.st.finish(peer,silent=True)
        with self.assertRaises(DeskError):
            self.call('permissions',value=dict(search=True,commands=True,peer_tools='none'))

    def test_protocol_never_publishes_marker_or_partial_decision(self):
        self.assertIsNone(agents.peer_answer(' [[PASS]] '))
        self.assertEqual(agents.peer_answer('[[REPLY]]\r\n@codex 请答'),'@codex 请答')
        for s in ['','没关系','[[PASS]]\n说明','[[REPLY]]','[[REPLY]]\n[[PASS]]']:
            with self.assertRaises(DeskError):agents.peer_answer(s)

if __name__=='__main__':
    unittest.main()
