"""Exercise an entire agenda using the same store, publication, quota, and worker paths."""
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from agents import prompt,Disconnected,client_error
from clients import incremental
from desktop import dispatch
from research import plan,compact,request_for_input
from store import Store,DeskError,PEER,now
from turns import Runner


class Research(unittest.TestCase):
    def setUp(self):
        root=tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.st=Store(root.name)
        self.profiles={w:dict(name=w,model=w,effort='high') for w in PEER}
        self.rid=self.st.create('研讨测试',profiles=self.profiles,peer_mode='off')[0]
        self.s=self.st.research

    def start(self,**overrides):
        data=dict(action='study',op='start',topic='如何验证长期稳定性？',agenda=['误差','性能'],
                  depth=3,lead='codex',room=self.rid,direct=True)
        self.sid=dispatch(self.st,dict(data,**overrides))['id']
        return self.sid

    def act(self,op,**kw):
        return dispatch(self.st,dict(action='study',op=op,id=self.sid,room=self.rid,**kw))

    def view(self):
        return self.st.snapshot(self.rid)['studies'][0]

    def take(self):
        jobs=self.st.waiting(self.rid)
        self.assertEqual(len(jobs),1)
        rid,who,side=jobs[0]
        return self.st.claim(who,room=rid,private=side)

    def publish(self,answer='小结：有证据。'):
        job=self.take()
        self.st.finish(job,answer)
        return job

    def test_end_to_end_and_no_infinite_chat(self):
        self.start()
        phases=[]
        for i in range(7):
            j=self.publish(f'小结：阶段{i}\n未决：重测\n来源 https://example.org/{i}')
            self.assertEqual(j['role'],('codex','gemini')[i%2])
            phases.append(j['study']['phase'])
            self.assertEqual(len(j['study']['record']),i)
        self.assertEqual(phases,['explore','check','resolve']*2+['report'])
        self.assertIn('阶段0',prompt(j))
        self.assertIn('https://example.org/0',prompt(j))
        self.assertIn('综合报告',prompt(j))
        self.assertNotIn('auto_epoch',prompt(j))
        self.assertEqual(self.view()['state'],'complete')
        self.assertFalse(self.st.waiting(self.rid))
        self.st.send(self.rid,'me','@codex 新问题',None,trigger=True)
        self.publish('仅针对新问题的回答')
        self.assertEqual(self.st.snapshot(self.rid)['messages'][-1]['status'],'pending')
        self.assertEqual(len(self.view()['steps']),7)
        self.start_after_review()

    def start_after_review(self):
        with self.assertRaises(DeskError):
            self.start()
        mid=self.st.snapshot(self.rid)['messages'][-1]['id']
        self.st.control(self.rid,'block',mid=mid)
        previous=self.sid
        self.start(agenda=['新方向'])
        self.assertNotEqual(previous,self.sid)
        self.assertEqual(len(self.st.snapshot(self.rid)['studies']),2)
        with self.assertRaises(DeskError):
            self.s.action(self.rid,previous,'end')

    def test_plan_from_approved_body_only(self):
        self.start(agenda=[],direct=False)
        self.assertEqual(self.publish('问题 1：原文私密\n问题 2：草稿')['study']['phase'],'plan')
        draft=self.view()['steps'][0]['answer']
        self.assertFalse(self.st.waiting(self.rid))
        self.assertFalse(self.view()['agenda'])
        self.st.control(self.rid,'approve','问题 1：方向甲\n问题 2：方向乙\n问题 3：方向丙',draft)
        j=self.take()
        self.assertEqual(j['study']['focus'],'方向甲')
        self.assertNotIn('原文私密',prompt(j))
        self.assertEqual(self.view()['agenda'],['方向甲','方向乙','方向丙'])
        self.assertEqual(len(plan('不按约定格式的规划')),3)
        self.assertEqual(plan('**问题一：为什么**\n2. 怎么做'),['为什么','怎么做'])

    def test_input_needed_wrap_and_manual_end(self):
        self.start()
        self.publish('没有拿到全文。\n需要用户补充：请提供 PDF')
        self.assertEqual(self.view()['state'],'paused')
        self.assertFalse(self.st.waiting(self.rid))
        self.act('wrap')
        self.assertEqual(self.take()['study']['phase'],'report')
        self.act('end')
        self.assertEqual(self.view()['state'],'stopped')
        self.assertFalse(self.st.waiting(self.rid))
        with self.assertRaises(DeskError):
            self.act('resume')

    def test_input_only_on_last_line_and_same_step_after_supplement(self):
        for line in ('需要用户补充：无。','**需要用户补充**: 不需要','需要用户补充：示例\n我已拿到原文',
                     '> 需要用户补充：这是引用','需要用户补充： **'):
            self.assertFalse(request_for_input(line),line)
        self.start(agenda=['核实原文'],depth=2)
        j=self.publish('小结：缺原文\n**需要用户补充：** 请提供 PDF。 \n')
        run=self.view()
        self.assertEqual(run['state'],'paused')
        self.assertEqual(run['note'],'请提供 PDF。')
        with self.assertRaises(DeskError):
            self.act('resume',last=j['id']+1,supplement='过期材料')
        with self.assertRaises(DeskError):
            self.act('resume',last=j['id'],supplement='a'*2001)
        self.act('resume',last=j['id'],supplement='请以公开的第二版为准')
        resumed=self.publish('小结：已核实')
        self.assertEqual((resumed['role'],resumed['study']['phase']),(j['role'],'explore'))
        self.assertEqual(len(resumed['study']['supplements']),1)
        self.assertNotIn('过期材料',prompt(resumed))
        next_job=self.publish('无需补充。\n需要用户补充：暂无')
        self.assertEqual(next_job['study']['phase'],'check')
        self.assertIn('请以公开的第二版为准',prompt(next_job))
        report=self.publish('需要用户补充：确定采用哪个版本？')
        self.act('resume')
        final=self.publish('版本二的报告')
        self.assertEqual(final['study']['phase'],'report')
        self.assertEqual(report['role'],final['role'])
        self.assertEqual(self.view()['state'],'complete')

    def test_unfinished_plan_never_falls_back_until_new_reply(self):
        self.start(agenda=[])
        self.publish('需要用户补充: 确定目标')
        self.assertEqual(self.view()['agenda'],[])
        self.act('resume')
        self.assertEqual(self.publish('1. 标准\n2. 对照')['study']['phase'],'plan')
        self.assertEqual(self.take()['study']['focus'],'标准')

    def test_hold_saves_running_reply_wrap_waits_for_approval(self):
        self.start(direct=False)
        j=self.take()
        self.act('hold')
        self.st.finish(j,'保留正在写的结果')
        self.assertEqual(self.view()['state'],'paused')
        self.assertFalse(self.st.waiting(self.rid))
        with self.assertRaises(DeskError):
            self.act('resume')
        self.act('wrap')
        mid=self.view()['steps'][0]['answer']
        self.st.control(self.rid,'approve',mid=mid)
        self.assertEqual(self.take()['study']['phase'],'report')

    def test_deadline_both_sides_and_failed_turn_resume(self):
        self.start(minutes=1)
        j=self.take()
        with patch('research.now',return_value=now()+61000):
            self.st.finish(j,'一次即可')
            self.assertEqual(self.view()['state'],'paused')
            self.assertFalse(self.st.waiting(self.rid))
            with self.assertRaises(DeskError):
                self.act('resume')
            self.act('resume',minutes=10)
        j=self.take()
        self.st.finish(j,error='等待客户端响应超时')
        self.assertEqual(self.view()['state'],'paused')
        self.act('resume')
        retry=self.take()
        self.assertEqual(j['id'],retry['id'])
        self.assertEqual(j['study'],retry['study'])
        self.assertNotEqual(j['attempt'],retry['attempt'])
        self.st.finish(j,'迟到的结果')
        self.st.finish(retry,'二次成功')
        with patch('store.now',return_value=now()+900000):
            self.assertTrue(self.take()['held'])
        self.assertEqual(self.view()['state'],'paused')
        self.assertNotIn('迟到的结果',str(self.st.snapshot(self.rid)))

    def test_stopping_conditions_and_manual_resume(self):
        self.st.control(self.rid,'stops',dict(peer_limit=1,quota_stops={}))
        self.start()
        self.publish()
        self.publish()
        self.assertEqual(self.view()['state'],'paused')
        self.assertIn('次数上限',self.view()['note'])
        self.st.control(self.rid,'stops',dict(peer_limit=0,quota_stops={'codex:10080':40}))
        self.act('resume')
        p=self.take()
        self.assertIn('preflight',p)
        self.st.claim(p['role'],(p['preflight'],'低于额度'),self.rid,False)
        self.assertEqual(self.view()['state'],'paused')
        self.assertFalse(self.st.waiting(self.rid))
        self.act('resume')
        p=self.take()
        self.assertIn('preflight',p)

    def test_side_not_shared_or_cancelled_and_no_replay_after_restart(self):
        self.start()
        self.st.aside(self.rid,'gemini','侧边不可见')
        private=self.st.claim('gemini',room=self.rid,private=True)
        j=self.st.claim('codex',room=self.rid,private=False)
        self.assertNotIn('侧边不可见',prompt(j))
        self.act('end')
        self.assertFalse(self.st.still_running(j))
        self.assertTrue(self.st.still_running(private))
        self.st.finish(private,'侧边结果')
        self.start()
        self.publish()
        self.st.interrupt_turns()
        self.assertEqual(self.view()['state'],'paused')
        self.assertFalse(self.st.waiting(self.rid))
        self.act('resume')
        self.assertNotIn('侧边结果',prompt(self.take()))

    def test_redaction_policy_and_blocked(self):
        self.start()
        self.publish('API_KEY=xxxx123456789')
        draft=self.view()['steps'][0]
        self.assertEqual(draft['status'],'pending')
        self.st.control(self.rid,'block',mid=draft['answer'])
        self.assertEqual(self.view()['state'],'paused')
        self.act('resume')
        j=self.take()
        self.assertNotIn('xxxx123',prompt(j))
        self.assertEqual(j['study']['phase'],'explore')
        self.st.control(self.rid,'policy',dict(mode='review'))
        self.st.finish(j,'重新回复')
        self.assertEqual(self.view()['steps'][-1]['status'],'pending')

    def test_interject_does_not_cancel(self):
        self.start()
        j=self.take()
        self.st.send(self.rid,'me','@codex 补充条件',None,trigger=True)
        self.assertTrue(self.st.still_running(j))
        self.assertEqual(self.st.pending_mentions(j)[0]['body'],'@codex 补充条件')
        self.st.accept_mentions(j,self.st.pending_mentions(j),'steer')
        self.st.finish(j,'完成补充内容')
        self.assertFalse(self.st.waiting(self.rid))
        step=self.view()['steps'][-1]
        self.assertEqual(step['status'],'pending')  # study-only release never applies to a merged direct question
        self.st.control(self.rid,'approve',mid=step['answer'])
        self.act('resume')
        self.assertIn('补充条件',prompt(self.take()))

    def test_bookmarks_stay_local_and_require_release(self):
        self.start(direct=False)
        self.publish('待处理')
        mid=self.view()['steps'][0]['answer']
        data=dict(action='bookmark',id=mid,category='分歧',note='只给自己看',room=self.rid)
        with self.assertRaises(DeskError):
            dispatch(self.st,data)
        self.st.control(self.rid,'approve',mid=mid)
        dispatch(self.st,data)
        self.assertEqual(self.st.snapshot(self.rid)['bookmarks'][0]['category'],'分歧')
        self.assertNotIn('只给自己看',prompt(self.take()))
        second,_=self.st.create('其他讨论',profiles=self.profiles)
        with self.assertRaises(DeskError):
            dispatch(self.st,dict(data,room=second))
        self.assertFalse(self.st.snapshot(second)['bookmarks'])
        dispatch(self.st,dict(data,category=None))
        self.assertFalse(self.st.snapshot(self.rid)['bookmarks'])

    def test_validation_single_live_and_stop_before_launch(self):
        for kw in [dict(topic=' '),dict(depth=8),dict(lead='other'),dict(minutes=-1),dict(direct=1),
                   dict(agenda='string'),dict(agenda=['a']*9),dict(topic='TOKEN=abcdefghij')]:
            with self.assertRaises(DeskError):
                self.start(**kw)
        self.start()
        with self.assertRaises(DeskError):
            self.start()
        self.act('hold')
        self.assertFalse(self.st.waiting(self.rid))
        self.act('resume')
        self.assertEqual(self.take()['study']['phase'],'explore')
        self.act('end')
        self.st.control(self.rid,'delete','研讨测试')
        with self.st.db() as db:
            self.assertFalse(db.execute('SELECT 1 FROM study_steps').fetchone())

    def test_explicit_material_survives_long_room_with_distinct_roles(self):
        initial=self.st.send(self.rid,'me','早期设定：固定样本','both')
        self.s.mark(self.rid,initial['id'],'资料','不发送我的备注')
        for i in range(55):
            self.st.send(self.rid,'me','背景 '+str(i),'both')
        self.st.control(self.rid,'stops',dict(peer_limit=0,quota_stops={}))
        self.start(agenda=['检验 '+str(i) for i in range(8)],depth=5,materials=[initial['id']],perspective='evidence')
        for i in range(41):
            job=self.take()
            self.assertNotIn('早期设定',str(job['context']))
            self.assertIn('早期设定',prompt(job))
            self.assertIn('原始证据' if i%2==0 else '替代解释',prompt(job))
            self.assertNotIn('不发送我的备注',prompt(job))
            self.st.finish(job,'正文'*1500+'\n小结：结论编号 '+str(i)+'\n未决：尚待查证。')
        self.assertEqual(job['study']['phase'],'report')
        self.assertIn('结论编号 0',str(job['study']['record']))
        self.assertEqual(len(job['study']['record']),40)
        self.assertEqual(self.view()['state'],'complete')
        self.assertFalse(self.st.waiting(self.rid))

    def test_future_agenda_editing_keeps_active_and_past_phases(self):
        self.start(depth=2)
        j=self.take()
        self.s.revise(self.rid,self.sid,j['id'],['追加问题'])
        self.assertTrue(self.st.still_running(j))
        self.st.finish(j,'不丢失')
        self.assertEqual(self.view()['agenda'],['误差','追加问题'])
        with self.assertRaises(DeskError):
            self.s.revise(self.rid,self.sid,j['id'],['过时版本'])
        self.publish()
        self.assertEqual(self.take()['study']['focus'],'追加问题')

    def test_manual_material_rejects_blocked_other_room_or_excessive_posts(self):
        _,post=self.st.create('其他讨论',body='其他内容')
        with self.assertRaises(DeskError):
            self.start(materials=[post['id']])
        p=self.st.send(self.rid,'me','资料'*6000,'both')
        q=self.st.send(self.rid,'me','补充'*6000,'both')
        with self.assertRaises(DeskError):
            self.start(materials=[p['id'],q['id']])
        self.st.send(self.rid,'me','@codex 起始',None,trigger=True)
        self.publish('不可使用的草稿')
        draft=self.st.snapshot(self.rid)['messages'][-1]
        self.st.control(self.rid,'block',mid=draft['id'])
        with self.assertRaises(DeskError):
            self.start(materials=[draft['id']])

    def test_opt_in_disconnect_retry_exactly_once_per_step(self):
        for value in ('401 connection','429 network','quota error','unrecognized','invalid model'):
            self.assertNotIsInstance(client_error(value,'codex'),Disconnected)
        self.assertIsInstance(client_error('network unreachable','codex'),Disconnected)
        calls=[]
        def fail(job,report,stop):
            calls.append((job['id'],job['commands']))
            report('暂时无法连接','',dict(events=[],terminal=now()))
            raise Disconnected('连接中断')
        r=Runner(self.st,fail)
        self.addCleanup(r.close)
        with patch('turns.RETRY_WAIT',.01):
            self.start(retry=True)
            r.notify(self.rid)
            for _ in range(100):
                if self.view()['state']=='paused':
                    break
                time.sleep(.02)
        self.assertEqual(calls,[(1,False),(1,False)])
        a=self.st.snapshot(self.rid)['turns'][0]['attempts']
        self.assertEqual([x['state'] for x in a],['failed','failed'])
        self.assertFalse(self.st.waiting(self.rid))

    def test_cancel_during_backoff_and_quota_recheck(self):
        self.st.control(self.rid,'stops',dict(peer_limit=0,quota_stops={'codex:any':25}))
        self.start(retry=True)
        p=self.take()
        j=self.st.claim(p['role'],(p['preflight'],''),self.rid,False)
        self.assertEqual(self.st.finish(j,error='网络',disconnected=True),'retry')
        self.assertIn('preflight',self.take())
        self.act('end')
        self.assertFalse(self.st.waiting(self.rid))
        self.assertFalse(self.st.still_running(j))

    def test_disconnect_is_not_replayed_without_permission_or_after_intervention(self):
        for opt in (False,True):
            self.start(retry=opt)
            j=self.take()
            if opt:
                self.act('hold')
            self.assertIsNone(self.st.finish(j,error='网络',disconnected=True))
            self.assertFalse(self.st.waiting(self.rid))
            self.act('end')

    def test_real_runner_five_stage_and_alternating_leads(self):
        calls=[]
        def fake(job,report,stop):
            self.assertTrue(job['study'])
            calls.append((job['role'],job['study']['phase']))
            return '','**证据** 本轮内容\n小结：新增证据。'
        r=Runner(self.st,fake)
        self.addCleanup(r.close)
        self.start(depth=5,lead='gemini')
        r.notify(self.rid)
        for _ in range(200):
            if self.view()['state']!='active':
                break
            time.sleep(.02)
        self.assertEqual(self.view()['state'],'complete')
        self.assertEqual([a for a,_ in calls],['gemini','codex']*5+['gemini'])
        self.assertEqual(calls[3],('codex','stress'))
        self.assertEqual(calls[-1],('gemini','report'))
