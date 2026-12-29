"""Hosted meetings use temporary databases, fixed replies and isolated native IDs."""
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
import uuid
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from agents import Disconnected, prompt
from desktop import dispatch
from store import Store, DeskError, now
from turns import Runner
from seminar_protocol import addresses, default_config, dumps


def model(slug):
    return dict(model=slug,name=slug,levels=['low','high'],default='high')


MODELS=dict(codex=[model('gpt-6.3-astra'),model('gpt-6.2-sol')],gemini=[model('gemini-4-neon')])
PLAN=dict(goal='评估两种测量方法',agenda=['如何比较？','怎样复现？'],index=1,
          assignments=dict(a='测量误差',b='统计偏差'),limits='2 小时',max_minutes=120,min_minutes=10,
          quota={'codex:300':10})


class Meeting(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.st=Store(Path(tmp.name))
        self.s=self.st.seminar
        self.s.models=MODELS
        self.s.defaults(dict(people={'b':{'provider':'gemini'}}))
        self.ids={}
        self.rid=self.s.create()

    def op(self,op,**kw):
        return dispatch(self.st,dict(action='seminar',op=op,room=self.rid,**kw),models=MODELS)

    def snapshot(self):
        return self.st.snapshot(self.rid)

    def view(self):
        return self.snapshot()['seminar']

    def get(self,role,side=False,record=True):
        j=self.st.claim(role,room=self.rid,private=side)
        self.assertTrue(j,'no job for '+role)
        if record:
            k=(role,side)
            if not j['continuing']:
                self.ids[k]=str(uuid.uuid4())
            self.st.record_session(j,self.ids[k],{})
        return j

    def done(self,j,body):
        self.st.finish(j,body if isinstance(body,str) else dumps(body))

    def reply(self,role,body,side=False):
        j=self.get(role,side)
        self.done(j,body)
        return j

    def plan(self,**cfg):
        self.op('send',body='筹备内容',nonce='setup-1')
        self.reply('chair',dict(action='plan',message='计划概要',plan=PLAN,config=cfg))

    def start(self,**cfg):
        self.plan(**cfg)
        self.op('start',revision=1)

    def drafts(self,**cfg):
        self.start(**cfg)
        self.reply('a','初稿一')
        self.reply('b','初稿二')

    def note(self,body,about=None):
        j=self.get('scribe')
        self.done(j,dict(seq=j['upto'],note=body,about=about or j['upto']))
        return j

    def test_first_run_permissions_and_role_scoped_search(self):
        cfg=default_config(MODELS)
        self.assertEqual([w for w,p in cfg['people'].items() if p['search']],['chair','a','b'])
        self.assertFalse(cfg['experiments'] or cfg['gpu'])
        for p in cfg['people'].values():
            self.assertFalse(p['memory'] or p['commands'])
            self.assertEqual(p['history'],dict(client='off',desk='off'))
        self.op('defaults',config=dict(people=dict(chair=dict(search=False),b=dict(search=False))))
        self.rid=self.s.create()
        self.op('send',body='请安排能联网的成员查阅资料')
        chair=self.get('chair')
        self.assertFalse(chair['search'])
        self.assertIn('你本人未获联网搜索授权',prompt(chair))
        self.assertNotIn('本讨论已关闭联网搜索',prompt(chair))
        self.assertTrue(chair['context']['config']['people']['a']['search'])
        self.done(chair,dict(action='plan',message='计划',plan=PLAN))
        self.op('start',revision=1)
        self.assertTrue(self.reply('a','初稿一')['search'])
        self.assertFalse(self.reply('b','初稿二')['search'])
        self.assertFalse(self.get('chair')['search'])
        self.assertFalse(self.get('scribe')['search'])

    def test_chair_web_and_history_stay_available_across_phases(self):
        self.op('defaults',config=dict(people=dict(chair=dict(search=True,memory=True,
            history=dict(client=['demo'],desk='all')))))
        self.rid=self.s.create()
        self.op('send',body='先查项目历史和公开资料')
        planning=self.reply('chair',dict(action='plan',message='计划',plan=PLAN))
        self.assertIn('开场简短',prompt(planning))
        self.assertNotIn('不做其他调研',prompt(planning))
        self.assertFalse(self.st.claim('a',room=self.rid))
        self.op('aside',who='chair',body='再核查一下',reference=None)
        ready=self.reply('chair','已核查',side=True)
        self.op('start',revision=1)
        self.reply('a','初稿一')
        self.reply('b','初稿二')
        live=self.get('chair')
        for job in (planning,ready,live):
            self.assertTrue(job['search'] and job['codex_memory'])
            self.assertFalse(job['commands'])
            self.assertEqual(job['history'],dict(codex=['demo'],desk='all'))
            for phrase in ('内置网页搜索','read_codex_history','read_desk_history'):
                self.assertIn(phrase,prompt(job))

    def test_dialogue_plan_consent_defaults_and_switch(self):
        chat=self.st.create('普通讨论')[0]
        config=default_config(MODELS)
        self.assertEqual(config['people']['scribe']['model'],'gpt-6.2-sol')
        self.assertEqual(config['people']['scribe']['effort'],'low')
        self.op('defaults',config={'people':{'b':{'provider':'codex','specialty':'代码审查'}}})
        self.assertEqual(self.view()['config']['people']['b']['provider'],'gemini')
        new=self.s.create()
        self.assertEqual(self.st.snapshot(new)['seminar']['config']['people']['b']['specialty'],'代码审查')
        self.plan(people={'b':{'provider':'codex','effort':'low'}})
        self.assertFalse(self.st.waiting(self.rid))
        self.assertTrue(all(m['status']=='brief' for m in self.snapshot()['messages']))
        self.assertEqual(self.view()['state'],'ready')
        self.op('send',body='讨论时间改成半小时')
        with self.assertRaises(DeskError):
            self.op('start',revision=1)
        self.reply('chair',dict(action='plan',plan={'max_minutes':30},message='已修改'))
        with self.assertRaises(DeskError):
            self.op('start',revision=1)
        self.op('start',revision=2)
        a=self.get('a')
        self.s.select('chat',chat)
        self.s.select('seminar',self.rid)
        prefs=Store(self.st.root).snapshot()['seminarPreferences']
        self.assertEqual((prefs['chat'],prefs['seminar'],prefs['mode']),(chat,self.rid,'seminar'))
        self.assertTrue(self.st.still_running(a))
        self.assertEqual(self.get('b')['profile']['provider'],'codex')
        self.assertNotIn('筹备内容',prompt(a))
        self.assertFalse(self.st.find_messages('理论'))
        self.assertFalse(self.st.find_messages('测量误差'))
        for invalid in (lambda:self.st.send(self.rid,'me','越界','both'),lambda:self.st.join(self.rid,'codex'),
                        lambda:self.s.select('chat',self.rid),lambda:self.st.control(self.rid,'peer_mode','auto'),
                        lambda:self.op('start',revision=2)):
            with self.assertRaises(DeskError):
                invalid()

    def test_drafts_dont_interrupt_and_host_reads_only_incremental_notes(self):
        self.start()
        a=self.get('a')
        self.done(a,'初稿甲')
        b=self.get('b')
        self.assertNotIn('初稿甲',prompt(b))
        self.assertEqual(self.st.pending_mentions(b),[])
        self.note('开始')
        host=self.get('chair')
        self.assertIn('初稿甲',prompt(host))
        self.assertEqual([v['note'] for v in host['context']['minutes']],['开始'])
        self.done(host,dict(action='wait',message=''))
        self.note('更正开题',1)
        self.assertFalse(self.st.claim('chair'))
        self.done(b,'初稿乙')
        j=self.get('chair')
        self.assertNotIn('初稿甲',prompt(j))
        self.assertIn('初稿乙',prompt(j))
        self.assertEqual(j['context']['minutes'],[dict(seq=2,about=1,note='更正开题')])
        self.done(j,dict(action='discuss',message='请核查',order=['b','a']))
        self.assertFalse(self.st.claim('a'))
        talk=self.reply('b','B 的未点名发言')
        self.assertIn('初稿甲',prompt(talk))
        self.assertFalse(self.st.claim('chair'))
        final=self.reply('a','交叉核验的结论')
        self.assertIn('B 的未点名发言',prompt(final))
        j=self.get('chair')
        self.assertEqual(j['context']['minutes'],[])
        self.assertNotIn('B 的未点名发言',prompt(j))
        self.assertIn('交叉核验的结论',prompt(j))
        self.done(j,dict(action='read',message='核对证据',refs=[5]))
        lookup=self.get('chair')
        self.assertEqual(lookup['context']['public'][0]['quotes'][0]['seq'],5)

    def test_steer_is_targeted_deduplicated_and_reference_limited(self):
        self.start()
        a=self.get('a')
        self.op('send',body='@B 无关消息')
        mid=self.op('send',body='@A 补充一项',refs=[1],nonce='one')['id']
        self.assertEqual(mid,self.op('send',body='@A 补充一项',refs=[1],nonce='one')['id'])
        updates=self.st.pending_mentions(a)
        self.assertEqual(len(updates),1)
        self.assertNotIn('无关消息',dumps(updates))
        self.assertEqual(updates[0]['quotes'][0]['seq'],1)
        self.st.accept_mentions(a,updates,'steer')
        self.assertFalse(self.st.pending_mentions(a))
        self.done(a,'独立调研')
        self.op('send',body='@A 请答复')
        other=self.get('a')
        self.assertEqual(prompt(other).count('无关消息'),1)
        self.assertNotIn('补充一项',prompt(other))
        self.assertEqual(self.snapshot()['turns'][1]['mentions'][0]['delivery'],'steer')
        self.assertEqual(addresses('> @主持人\n`@A`\nabc@b.com @讨论者B'),{'b'})

    def test_unconfirmed_steer_keeps_original_and_prioritizes_supplement(self):
        self.start()
        a,b=self.get('a'),self.get('b')
        self.op('send',body='@A 异步更新甲')
        self.op('send',body='@B 异步更新乙')
        self.assertEqual(self.st.pending_mentions(b),[])
        self.st.accept_mentions(a,self.st.pending_mentions(a),'waiting')
        self.done(b,'第一份初稿')
        self.done(a,'第二份初稿')
        for role,tag in [('a','甲'),('b','乙')]:
            j=self.get(role)
            self.assertEqual(j['kind'],'followup')
            self.assertEqual(prompt(j).count('异步更新'+tag),1)
        self.assertIn('第二份初稿',str(self.snapshot()['messages']))

    def test_host_steer_includes_late_corrections_once(self):
        self.start()
        self.reply('a','初稿甲')
        j=self.get('chair')
        self.note('较迟送达')
        self.reply('b','初稿乙')
        changes=self.st.pending_mentions(j)
        self.assertEqual(changes[0]['minutes'][0]['note'],'较迟送达')
        self.assertFalse(changes[0]['schedule'])
        self.st.accept_mentions(j,changes,'steer')
        self.done(j,dict(action='discuss',order=['a'],message='请汇总'))
        self.reply('a','汇总')
        k=self.get('chair')
        self.assertFalse(k['context']['minutes'])
        self.assertNotIn('初稿乙',prompt(k))

    def start_phased_meeting(self):
        agenda=['独立调研与初稿','第一轮交叉讨论','第二轮交叉讨论','第三轮交叉讨论','总结报告']
        self.op('send',body='交叉讨论三轮后汇总')
        self.reply('chair',dict(action='plan',message='安排',plan=dict(PLAN,agenda=agenda)))
        self.op('start',revision=1)
        return agenda

    def test_retry_legacy_chair_advances_discussion_rounds_without_new_drafts(self):
        self.start_phased_meeting()
        self.reply('a','初稿一')
        self.reply('b','初稿二')
        chair=self.get('chair')
        self.st.finish(chair,error='切换议题需要重新布置独立调研。')
        self.st.interrupt_turns()
        self.op('resume')
        self.op('retry',id=chair['id'])
        self.assertTrue(self.view()['phased'])
        for index in (2,3,4):
            decision=self.reply('chair',dict(action='discuss',order=['a','b'],message='交叉核验',
                                             plan=dict(index=index,open='核实样本量')))
            if index==2:
                self.assertEqual(decision['id'],chair['id'])
                self.assertIn('retry_hint',decision['context'])
            else:
                self.assertNotIn('retry_hint',decision['context'])
            self.assertEqual(decision['context']['next_stage'],dict(action='discuss',index=index))
            plan=self.view()['plan']
            self.assertEqual((plan['index'],plan['open']),(index,'核实样本量'))
            self.assertFalse(self.st.claim('b'))
            for role in ('a','b'):
                self.assertEqual(self.reply(role,'本轮核验完成')['kind'],'speak')
        self.reply('chair',dict(action='finish',plan=dict(index=5),message='完成',report='核验结果'))
        view=self.view()
        self.assertEqual((view['state'],view['plan']['index'],view['report']),('finished',5,'核验结果'))

    def test_phase_changes_require_the_next_action_and_the_same_research(self):
        self.start_phased_meeting()
        self.reply('a','甲')
        self.reply('b','乙')
        chair=self.get('chair')
        for action,patch in [('finish',dict(index=2)),('finish',dict(index=5)),('wait',dict(index=2)),
                             ('discuss',dict(index=3)),('discuss',dict(index=2,goal='换个研究对象')),
                             ('discuss',dict(index=2,materials='全新题面'))]:
            with self.subTest(action=action,patch=patch),self.assertRaises(DeskError):
                self.done(chair,dict(action=action,message='继续',order=['a','b'],report='报告',plan=patch))
        self.assertEqual(self.view()['plan']['index'],1)
        self.assertFalse(self.view()['report'])
        self.assertFalse(self.st.claim('a'))

    def test_actual_topic_change_requires_drafts_and_retry_hint_stays_local(self):
        self.drafts()
        self.assertFalse(self.view()['phased'])
        chair=self.get('chair')
        self.assertNotIn('next_stage',chair['context'])
        with self.assertRaises(DeskError) as e:
            self.done(chair,dict(action='discuss',order=['a','b'],plan=dict(index=2),message='换题'))
        self.st.finish(chair,error=str(e.exception))
        self.op('retry',id=chair['id'])
        retry=self.get('chair')
        self.assertIn('retry_hint',retry['context'])
        self.done(retry,dict(action='topic',plan=dict(index=2),message='新问题'))
        for role in ('a','b'):
            writer=self.get(role)
            self.assertEqual(writer['kind'],'draft')
            self.assertNotIn('retry_hint',writer['context'])
        self.assertEqual(self.view()['plan']['index'],2)

    def test_discuss_cannot_skip_missing_draft_or_replace_agenda(self):
        agenda=self.start_phased_meeting()
        self.reply('a','初稿一')
        self.st.finish(self.get('b'),error='未提交')
        chair=self.get('chair')
        discuss=dict(action='discuss',order=['a','b'],message='交叉核验')
        with self.assertRaises(DeskError):
            self.done(chair,dict(discuss,plan=dict(index=2)))
        self.assertEqual(self.view()['schedule']['pending'],['b'])
        self.assertEqual(self.view()['plan']['index'],1)
        self.done(chair,dict(action='retry',assignee='b',message='请补交'))
        self.reply('b','初稿二')
        with self.assertRaises(DeskError):
            self.reply('chair',dict(discuss,plan=dict(agenda=['全新课题','无关问题'],index=2)))
        self.assertEqual(self.view()['plan']['agenda'],agenda)
        self.assertFalse(self.st.claim('a'))

    def test_recorder_queue_recovery_across_topics_and_atomic_commit(self):
        self.start()
        first=self.get('scribe')
        self.reply('a','初稿')
        self.reply('b','另一份')
        self.reply('chair',dict(action='topic',message='开展第二题',plan={'index':2},reason='证据不足'))
        self.assertFalse(self.st.claim('scribe'))
        self.assertEqual(len([t for t in self.snapshot()['turns'] if t['role']=='scribe']),1)
        self.done(first,dict(seq=1,note='开题'))
        second=self.note('新证据')
        self.assertTrue(second['continuing'])
        self.assertEqual(len(second['context']['public']),1)
        j=self.get('scribe')
        self.assertEqual(j['upto'],3)
        with self.assertRaises(DeskError):
            self.done(j,dict(seq=10,note='错误'))
        self.assertEqual(self.view()['recorded'],2)
        self.st.finish(j,error='断线')
        self.op('retry',id=j['id'])
        redo=self.get('scribe')
        self.assertEqual(redo['upto'],3)
        self.assertFalse(redo['continuing'])
        self.assertEqual(len(redo['context']['minutes']),2)
        self.done(redo,dict(seq=3,note=''))
        fourth=self.note('第二题')
        self.assertTrue(fourth['continuing'])
        self.assertEqual(fourth['context']['public'][0]['topic'],'怎样复现？')
        self.assertEqual([e['seq'] for e in self.view()['minutes']],[1,2,4])
        self.assertEqual(self.view()['recorded'],4)
        self.assertFalse(self.st.claim('scribe'))
        self.assertFalse(self.st.claim('chair'))
        self.assertEqual(len([m for m in self.snapshot()['messages'] if m['seq']]),4)

    def test_experiment_verification_finish_and_denials(self):
        self.drafts(experiments=True,people={'a':{'commands':True}})
        j=self.get('chair')
        denied=[dict(action='experiment',assignee='b'),dict(action='experiment',assignee='a',gpu=True),
                dict(action='discuss',config={'experiments':True},order=['a']),dict(action='discuss',order=['a','a'])]
        for request in denied:
            with self.assertRaises(DeskError):
                self.done(j,dict(request,message='实验'))
            self.assertTrue(self.st.still_running(j))
        self.done(j,dict(action='experiment',assignee='a',message='请核对数值'))
        a=self.get('a')
        self.assertTrue(a['commands'])
        self.assertEqual(a['kind'],'experiment')
        self.done(a,'实验值 4')
        b=self.reply('b','核对为 4')
        self.assertEqual(b['kind'],'verify')
        self.assertFalse(b['commands'])
        self.assertIn('实验值 4',prompt(b))
        self.reply('chair',dict(action='finish',message='简报',report='## 依据、局限与后续建议'))
        self.assertEqual(self.view()['state'],'finished')
        self.assertEqual(self.snapshot()['messages'][-1]['body'],'简报')
        self.assertTrue(self.view()['report'].startswith('##'))
        self.assertFalse(self.st.claim('a'))
        with self.assertRaises(DeskError):
            self.op('send',body='写一条')

    def test_privacy_stop_relaunch_and_retry(self):
        self.start(people={'a':{'memory':True}})
        j=self.get('a')
        self.assertTrue(j['codex_memory'])
        self.assertFalse(j['gemini_memory'])
        self.assertFalse(j['commands'])
        self.op('aside',who='a',body='私人咨询')
        side=self.reply('a','私聊回复',True)
        self.assertNotEqual(side['folder'],j['folder'])
        self.assertNotIn('私人咨询',prompt(self.get('scribe')))
        self.assertNotIn('私人咨询',prompt(self.get('b')))
        self.op('stop')
        self.assertEqual(self.view()['state'],'stopped')
        self.assertFalse(self.st.still_running(j))
        self.done(j,'迟到输出不可发布')
        self.assertNotIn('迟到输出',str(self.snapshot()['messages']))
        self.assertFalse(self.st.waiting(self.rid))
        self.op('resume')
        self.st.interrupt_turns()
        self.assertFalse(self.st.waiting(self.rid))
        self.assertEqual(self.view()['state'],'stopped')
        self.op('resume')
        self.assertEqual(self.get('a')['kind'],'draft')
        self.assertEqual(self.get('scribe')['upto'],1)

    def test_reminders_only_once_and_no_automatic_stop(self):
        self.start()
        with self.st.db(True) as db:
            db.execute('UPDATE seminars SET started=?',(now()-122*60000,))
        quota={'codex':dict(at=now(),windows=[dict(minutes=300,remaining=6)])}
        self.assertEqual(self.s.tick(quota),[self.rid])
        self.assertFalse(self.s.tick(quota))
        j=self.get('chair')
        self.assertIn('6%',prompt(j))
        self.assertIn('120 分钟',prompt(j))
        self.assertEqual(self.view()['state'],'live')
        self.assertEqual(self.get('a')['kind'],'draft')

    def test_pending_permissions_cannot_grant_tools_or_replace_members(self):
        self.drafts()
        req=dict(experiments=True,people={'a':{'commands':True}},gpu='仅测试设备')
        self.reply('chair',dict(action='permissions',message='申请本地实验',config=req))
        self.assertFalse(self.view()['config']['experiments'])
        with self.assertRaises(DeskError):
            self.op('decide',revision=1,allow=True)
        self.op('decide',revision=2,allow=False)
        j=self.get('chair')
        with self.assertRaises(DeskError):
            self.done(j,dict(action='permissions',message='换模型',config={'people':{'a':{'provider':'gemini'}}}))
        self.done(j,dict(action='permissions',message='再次申请',config=req))
        self.op('decide',revision=3,allow=True)
        self.reply('chair',dict(action='experiment',assignee='a',message='测量',gpu=True))
        work=self.get('a')
        self.assertTrue(work['commands'])
        self.assertEqual(work['context']['gpu'],'仅测试设备')
        self.op('send',body='@主持人 回收权限')
        self.reply('chair',dict(action='permissions',message='回收权限',config=dict(experiments=False,gpu='')))
        with self.assertRaises(DeskError):
            self.op('decide',revision=4,allow=True)

    def test_early_address_resume_preserves_the_verifier(self):
        self.drafts()
        self.reply('chair',dict(action='discuss',message='依次核验',order=['a','b']))
        self.reply('a','@主持人 申请追加实验')
        self.assertTrue(self.view()['schedule']['awaiting_decision'])
        self.assertFalse(self.st.claim('b'))
        self.reply('chair',dict(action='wait',message='先核验原始数据'))
        self.assertEqual(self.get('b')['kind'],'speak')

    def test_wait_for_busy_floor_speaker_and_queued_mention_recovery(self):
        self.drafts()
        self.reply('chair',dict(action='discuss',message='交替进行',order=['a','b']))
        a=self.get('a')
        self.op('send',body='@B 插一个问题')
        b=self.get('b')
        self.done(a,'核验一')
        self.assertIn('next_message',self.view()['schedule'])
        self.done(b,'问题回复')
        second=self.get('b')
        self.assertEqual(second['kind'],'speak')
        self.op('send',body='@B 会中补充')
        self.op('stop')
        self.op('resume')
        recovered=self.get('b')
        self.assertEqual(prompt(recovered).count('会中补充'),1)
        self.done(recovered,'交叉核验完成')
        self.assertFalse(self.st.claim('b'))

    def test_notes_with_late_steer_and_no_idle_replay(self):
        self.start()
        self.reply('a','一份初稿')
        host=self.get('chair')
        self.note('已有纪要')
        self.op('send',body='@主持人 再补充')
        prompt_job=self.st.before_prompt(host)
        self.assertEqual(prompt_job['context']['minutes'][0]['note'],'已有纪要')
        self.assertEqual(prompt(prompt_job).count('再补充'),1)
        self.assertFalse(self.st.pending_mentions(host))
        self.done(prompt_job,dict(action='wait',message=''))
        self.note('本条不叫醒主持人')
        self.assertFalse(self.st.claim('chair'))
        self.op('send',body='第三次补充')
        host=self.get('chair')
        self.assertEqual([n['note'] for n in host['context']['minutes']],['本条不叫醒主持人'])

    def test_rollback_scribe_save_on_transaction_failure(self):
        self.start()
        first=self.get('scribe')
        self.op('send',body='@主持人 一次补充')
        with patch.object(self.s,'save',side_effect=sqlite3.OperationalError('test')):
            with self.assertRaises(sqlite3.OperationalError):
                self.done(first,dict(seq=1,note='只应该出现一次'))
        self.assertEqual(self.view()['recorded'],0)
        self.assertFalse(self.view()['minutes'])
        self.assertTrue(self.st.still_running(first))
        self.done(first,dict(seq=1,note='只应该出现一次'))
        self.done(first,dict(seq=1,note='不得覆盖'))
        self.assertEqual(self.view()['minutes'],[dict(seq=1,about=1,note='只应该出现一次')])
        self.assertEqual(self.get('scribe')['upto'],2)

    def test_rebuild_keeps_instructions_out_of_recorders_and_host_recall_public_only(self):
        self.drafts()
        self.reply('chair',dict(action='discuss',order=['a','b'],message='开始',reason='原证据不足'))
        self.reply('a','未点名文本不进主持人会话')
        self.reply('b','完成')
        self.note('早期纪要')
        j=self.get('chair')
        self.st.finish(j,error='连接丢失')
        self.op('retry',id=j['id'])
        job=self.get('chair')
        self.assertFalse(job['continuing'])
        rebuilt=prompt(job)
        for text in ['筹备内容','早期纪要','原证据不足','完成']:
            self.assertIn(text,rebuilt)
        self.assertNotIn('未点名文本不进主持人会话',rebuilt)
        with self.assertRaises(DeskError):
            self.done(job,dict(action='read',refs=[999],message='核对'))
        self.assertTrue(self.st.still_running(job))
        self.assertNotIn('筹备内容',prompt(self.get('scribe')))

    def test_runner_disconnect_recovers_while_speakers_continue(self):
        entered=threading.Event()
        release=threading.Event()
        processed=[]
        def model_call(job,report,stop):
            role,ctx=job['role'],job['context']
            if role=='scribe':
                processed.append(job['upto'])
                if len(processed)==1:
                    entered.set()
                    release.wait(5)
                    raise Disconnected('模拟断线')
                return '',dumps(dict(seq=job['upto'],note='记录'))
            if role=='chair':
                if ctx['state']=='planning':
                    return '',dumps(dict(action='plan',message='开会计划',plan=PLAN))
                if ctx['schedule'].get('pending'):
                    return '',dumps(dict(action='wait',message=''))
                return '',dumps(dict(action='finish',message='完成',report='完整报告'))
            return '','初稿'
        def until(check):
            end=time.monotonic()+6
            while time.monotonic()<end:
                snap=self.snapshot()
                if check(snap):return snap
                time.sleep(.02)
            self.fail([(t['state'],t['error']) for t in snap['turns']])
        with patch('turns.RETRY_WAIT',.03):
            runner=Runner(self.st,invoke=model_call,read_quota=lambda who:[])
            try:
                self.op('send',body='模拟')
                runner.notify(self.rid)
                until(lambda d:d['seminar']['state']=='ready')
                self.op('start',revision=1)
                runner.notify(self.rid)
                self.assertTrue(entered.wait(3))
                view=until(lambda d:d['seminar']['state']=='finished')
                self.assertEqual(processed,[1])
                release.set()
                total=view['rooms'][0]['seq']
                view=until(lambda d:d['seminar']['recorded']==total)
                self.assertEqual(processed,[1]+list(range(1,total+1)))
                self.assertEqual(len(view['seminar']['minutes']),total)
            finally:
                release.set()
                runner.close()


    def test_quote_seen_in_steer_is_not_replayed_or_confused_with_other_unread_posts(self):
        self.start()
        a=self.get('a')
        self.op('send',body='@B 只被引用一次')
        self.op('send',body='@B 仍需补读一次')
        self.op('send',body='@A 新的补充',refs=[2])
        delivered=self.st.pending_mentions(a)
        self.assertEqual(delivered[0]['quotes'][0]['body'],'@B 只被引用一次')
        self.st.accept_mentions(a,delivered,'steer')
        self.done(a,'甲的初稿')
        self.op('send',body='@A 新问题')
        update=prompt(self.get('a'))
        self.assertEqual(update.count('仍需补读一次'),1)
        self.assertNotIn('只被引用一次',update)
        self.assertNotIn('新的补充',update)

    def test_last_draft_after_steer_recovers_one_idle_wait_only(self):
        self.start()
        self.reply('a','甲的初稿')
        chair=self.get('chair')
        self.reply('b','乙的初稿')
        self.st.accept_mentions(chair,self.st.pending_mentions(chair),'steer')
        self.done(chair,dict(action='wait'))
        continuation=self.get('chair')
        self.assertEqual(continuation['kind'],'continue')
        with self.assertRaises(DeskError):
            self.done(continuation,dict(action='wait'))
        self.done(continuation,dict(action='discuss',message='核验',order=['a','b']))
        self.assertEqual(self.get('a')['kind'],'speak')

    def test_pending_host_message_cannot_apply_outdated_decision_or_change_topic(self):
        self.drafts()
        chair=self.get('chair')
        self.op('send',body='不要切换议题')
        self.st.accept_mentions(chair,self.st.pending_mentions(chair),'waiting')
        self.done(chair,dict(action='topic',plan=dict(index=2),message='现在换题'))
        self.assertEqual(self.view()['plan']['index'],1)
        followup=self.get('chair')
        self.assertEqual(followup['kind'],'followup')
        self.assertIn('不要切换议题',prompt(followup))
        self.assertFalse(self.st.claim('a'))

    def test_no_duplicate_materials_or_private_working_notes_in_drafts(self):
        self.op('send',body='组织一次研究')
        plan=dict(PLAN,materials='原始题面只需要一次',open='主持人自用问题',findings='仅供统筹')
        self.reply('chair',dict(action='plan',plan=plan,message='同意后开会'))
        self.op('start',revision=1)
        for role in ('a','b','scribe'):
            text=prompt(self.get(role))
            self.assertEqual(text.count('原始题面只需要一次'),1)
            self.assertNotIn('主持人自用问题',text)
            self.assertNotIn('仅供统筹',text)

    def test_direct_followup_in_flight_wakes_waiting_chair_after_answer(self):
        self.start()
        self.reply('a','甲的初稿')
        b=self.get('b')
        self.op('send',body='@B 请核对新证据')
        self.done(b,'乙的初稿')
        self.reply('chair',dict(action='discuss',message='开始',order=['a','b']))
        self.assertFalse(self.st.claim('a'))
        self.reply('b','已核对')
        wake=self.get('chair')
        self.assertIn('已完成在途任务',prompt(wake))
        self.assertNotIn('已核对',prompt(wake))
        self.done(wake,dict(action='discuss',message='开始',order=['a','b']))
        self.assertEqual(self.get('a')['kind'],'speak')

    def test_two_balance_thresholds_and_invalid_plans(self):
        self.op('send',body='设置额度提醒')
        chair=self.get('chair')
        for patchset in (dict(min_minutes=121),dict(quota={'codex:300':[20,150]}),dict(quota={'x':10})):
            with self.assertRaises(DeskError):
                self.done(chair,dict(action='plan',plan=dict(PLAN,**patchset),message='请核对'))
        plan=dict(PLAN,quota={'codex:300':[65,20]})
        self.done(chair,dict(action='plan',plan=plan,message='请核对'))
        self.op('start',revision=1)
        for left,threshold in [(48,65),(19,20)]:
            read={'codex':dict(at=now(),windows=[dict(minutes=300,remaining=left)])}
            self.assertTrue(self.s.tick(read))
            self.assertFalse(self.s.tick(read))
            j=self.get('chair')
            self.assertIn(str(threshold)+'% 提醒线',prompt(j))
            self.done(j,dict(action='wait'))
            self.assertEqual(self.view()['state'],'live')

    def test_release_only_completed_group_sessions(self):
        from clients import Clients
        from unittest.mock import Mock
        clients=Clients(self.st)
        for key in [(self.rid,'a','group'),(self.rid,'scribe','group'),
                    (self.rid,'a','side'),('other','chair','group')]:
            clients.sessions[key]=Mock()
        self.drafts()
        result=self.st.finish(self.get('chair'),dumps(dict(action='finish',message='简报',report='完整报告')))
        self.assertEqual(result,'release_speakers')
        clients.release_group(self.rid,False)
        self.assertEqual(len(clients.sessions),3)
        for seq in range(1,5):
            result=self.st.finish(self.get('scribe'),dumps(dict(seq=seq,note='记录')))
        self.assertEqual(result,'release_group')
        clients.release_group(self.rid,True)
        self.assertEqual(set(clients.sessions),{(self.rid,'a','side'),('other','chair','group')})
        clients.close()

    def test_gemini_cli_check_redacts_accounts_and_separates_network_from_login(self):
        from clients import Clients
        from unittest.mock import Mock
        clients=Clients(self.st)
        for code,note,expected in [(1,'could not verify saved credentials: EOF','network'),
                                   (1,'Not signed in','login'),(0,'Signed in successfully','ready')]:
            with patch('clients.agy_executable',return_value='/mock/agy'), \
                    patch('clients.subprocess.run',return_value=Mock(returncode=code,stdout=note+' private@example.com')) as run, \
                    patch('clients.client_env',return_value={}):
                clients._check_gemini()
                self.assertEqual(run.call_args[0][0][1:],['login','--status'])
                self.assertEqual(clients.gemini_check['state'],expected)
                self.assertNotIn('private',str(clients.gemini_check))
        clients.close()

    def test_mixed_room_gemini_uses_stream_and_same_native_id_for_followup(self):
        from clients import Clients
        self.start()
        clients=Clients(self.st)
        self.addCleanup(clients.close)
        command=[sys.executable,'-IB','-u','-c',r"""
import json,sys,uuid
sid=str(uuid.uuid4())
for n,line in enumerate(sys.stdin):
    packet=json.loads(line)
    assert packet['event']=='user'
    data=json.loads(packet['message']['content'].split('\n')[-1])
    public=[row['body'] for row in data['public']]
    assert '筹备内容' not in str(data)
    if n==0:
        assert data['task']=='draft'
        assert public[-1]=='@B 连接期间的补充'
        reply='初稿完成'
    else:
        assert data['task']=='followup' and public==['@B 生成期间的补充']
        reply='补充已核实'
    print(json.dumps(dict(event='init',conversation_id=sid,init={})),flush=True)
    print(json.dumps(dict(event='result',conversation_id=sid,result=dict(response=reply,status='SUCCESS'))),flush=True)
"""]
        first=self.st.claim('b',room=self.rid)
        self.op('send',body='@B 连接期间的补充')
        arrived=[]
        def report(stage,summary='',metrics=None):
            self.st.progress(first,stage,summary,metrics)
            if stage=='等待模型回复' and not arrived:
                arrived.append(self.op('send',body='@B 生成期间的补充'))
                self.assertFalse(self.st.pending_mentions(first))
        with patch('clients.gemini_command',return_value=command) as launch:
            _,body=clients.generate(first,report,threading.Event())
            self.assertTrue(arrived)
            self.st.finish(first,body)
            second=self.st.claim('b',room=self.rid)
            self.assertTrue(second['continuing'])
            _,body=clients.generate(second,lambda *args:None,threading.Event())
            self.st.finish(second,body)
            self.assertEqual(launch.call_count,1)
        snap=self.snapshot()
        self.assertEqual([m['body'] for m in snap['messages'] if m['sender']=='b'],['@主持人　初稿完成','补充已核实'])
        self.assertEqual([x['delivery'] for t in snap['turns'] if t['role']=='b' for x in t['mentions']],['merged','next'])
        with self.st.db() as db:
            native=[r[0] for r in db.execute("""SELECT native FROM session_history h JOIN attempts a ON a.id=h.attempt
                JOIN turns t ON t.id=a.turn WHERE t.role='b'""")]
        self.assertEqual(native,[native[0]]*2)

    def test_finished_report_survives_archive_without_resume_and_live_delete_is_refused(self):
        self.drafts()
        title=self.snapshot()['rooms'][0]['title']
        with self.assertRaises(DeskError):
            self.st.control(self.rid,'delete',title)
        self.reply('chair',dict(action='finish',message='简报',report='归档应保留'))
        for n in range(4):
            self.note('纪要')
        for flag in [True,False]:
            self.st.control(self.rid,'archive',flag)
            self.assertEqual(self.view()['state'],'finished')
            self.assertEqual(self.view()['report'],'归档应保留')
            self.assertFalse(self.st.waiting(self.rid))
        _,sessions=self.st.control(self.rid,'delete',title)
        self.assertEqual({provider for provider,sid in sessions},{'codex','gemini'})
        self.assertIsNone(self.st.snapshot()['seminarPreferences']['seminar'])

    def test_long_multiple_rounds_have_no_chat_depth_or_recorder_queue_limit(self):
        self.drafts()
        first=self.get('scribe')
        for step in range(3):
            order=['a','b']*10
            self.reply('chair',dict(action='discuss',message='本阶段相互核验',order=order))
            for pos,role in enumerate(order):
                j=self.reply(role,'核验 '+str(step*len(order)+pos))
                self.assertLessEqual(len(j['context']['public']),4)
                self.assertEqual(j['context']['last'],pos==len(order)-1)
                if pos+1<len(order):
                    self.assertFalse(self.st.claim('chair'))
        self.reply('chair',dict(action='finish',message='完成',report='阶段汇总'))
        snap=self.snapshot()
        total=snap['rooms'][0]['seq']
        self.assertEqual(total,124)
        self.assertEqual(len([t for t in snap['turns'] if t['role']=='scribe']),1)
        self.done(first,dict(seq=1,note='第一条'))
        for seq in range(2,total+1):
            s=self.note('简记'+str(seq))
            self.assertTrue(s['continuing'])
            self.assertEqual([m['seq'] for m in s['context']['public']],[seq])
            self.assertNotIn('minutes',s['context'])
        self.assertEqual([m['seq'] for m in self.view()['minutes']],list(range(1,total+1)))
        self.assertFalse(self.st.waiting(self.rid))

    def test_attached_and_inline_citations_are_merged_in_order(self):
        self.start()
        a=self.get('a')
        self.op('send',body='@B 第二条')
        self.op('send',body='@A 请同时核对 [#2] 和 [#1]。',refs=[1])
        update=self.st.pending_mentions(a)
        self.assertEqual([m['seq'] for m in update[0]['quotes']],[1,2])

    def test_switching_between_two_running_rooms_does_not_cancel_either(self):
        chat=self.st.create('发送中的普通聊天',profiles={w:dict(name=w,model=w,effort='low')
                              for w in ('codex','gemini')},policy=dict(mode='room'))[0]
        self.st.send(chat,'me','@codex 普通讨论','codex',trigger=True)
        regular=self.st.claim('codex',room=chat)
        self.start()
        a=self.get('a')
        for mode,rid in [('chat',chat),('seminar',self.rid)]*3:
            self.s.select(mode,rid)
            self.assertTrue(self.st.still_running(regular))
            self.assertTrue(self.st.still_running(a))
        self.st.finish(regular,'普通讨论已完成')
        self.done(a,'独立调研完成')
        self.assertNotIn('普通讨论已完成',str(self.snapshot()['messages']))
        self.assertNotIn('独立调研完成',str(self.st.snapshot(chat)['messages']))
        self.assertEqual(self.st.snapshot(chat)['messages'][-1]['body'],'普通讨论已完成')

    def test_in_flight_decision_cannot_mutate_the_next_topic_early(self):
        self.start()
        self.reply('a','先交稿')
        self.reply('chair',dict(action='topic',plan=dict(index=2),message='进入第二题',reason='第一题可以结束'))
        self.assertEqual(self.view()['plan']['index'],1)
        self.assertEqual(self.view()['schedule']['pending'],['b'])
        self.assertIn('如何比较',prompt(self.get('b')))

    def test_stats_only_refresh_accounts_in_the_current_lineup(self):
        from unittest.mock import Mock
        self.plan(people=dict(b=dict(provider='codex')))
        runner=Mock()
        runner.status.return_value={}
        runner.quotas.snapshot.return_value={}
        dispatch(self.st,dict(action='sync',room=self.rid,stats=True),runner,MODELS)
        self.assertEqual(runner.quotas.snapshot.call_args.kwargs['providers'],{'codex'})
        self.op('start',revision=1)
        self.assertEqual(self.s.live_providers(),{'codex'})
