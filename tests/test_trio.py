"""Trio runs against isolated seminar stores, mock completions and synthetic identities."""
import json
import threading
import time
import unittest
from unittest.mock import patch
import test_seminar as fixtures
from agents import client_error, prompt
import api_agents
from clients import Clients
from desktop import dispatch
from seminar_protocol import addresses, labels, config_patch
from store import DeskError


class Trio(unittest.TestCase):
    setUp=fixtures.Meeting.setUp
    op=fixtures.Meeting.op
    snapshot=fixtures.Meeting.snapshot
    view=fixtures.Meeting.view
    get=fixtures.Meeting.get
    done=fixtures.Meeting.done
    reply=fixtures.Meeting.reply
    plan=fixtures.Meeting.plan
    start=fixtures.Meeting.start

    def test_no_chat_entry_and_old_data_preserved(self):
        chat=self.st.create('旧聊天')[0]
        self.s.select('chat',chat)
        snap=dispatch(self.st,dict(action='sync'),models=fixtures.MODELS)
        self.assertTrue(snap['seminarOnly'])
        self.assertEqual(snap['seminarPreferences']['chat'],chat)
        old=self.view()['config']
        old.pop('agents')
        old['people']['a']['specialty']='旧版能力'
        old['people']['a']['memory']=True
        with self.st.db(True) as db:
            db.execute('UPDATE seminar_preferences SET config=?',(json.dumps(old),))
        restored=self.st.snapshot(self.s.create())['seminar']['config']
        self.assertEqual(restored['agents']['codex']['specialty'],'旧版能力')
        self.assertEqual(restored['people']['a']['history']['client'],'off')

    def test_named_mentions_and_legacy(self):
        cfg=self.view()['config']
        self.assertEqual(addresses('@Codex 请查阅 @Gemini',cfg),{'a','b'})
        self.assertEqual(addresses('`@Codex`\n> @Gemini\n@主持人',cfg),{'chair'})
        self.assertFalse(addresses('person@codex.org @codexbot',cfg))
        cfg=config_patch(cfg,dict(people={'b':{'provider':'codex'}}),fixtures.MODELS)
        self.assertEqual(labels(cfg)['b'],'Codex B')
        self.assertEqual(addresses('@Codex B',cfg),{'b'})
        self.assertEqual(addresses('@Codex A @Codex B',cfg),{'a','b'})
        self.assertFalse(addresses('@Codex',cfg))
        self.assertEqual(addresses('@a @讨论者 B',cfg),{'a','b'})
        self.start(people=dict(b=dict(provider='codex')))
        self.assertIn('@Codex A @Codex B',self.snapshot()['messages'][-1]['body'])
        self.assertEqual(self.get('a')['kind'],'draft')
        self.assertEqual(self.get('b')['kind'],'draft')

    def test_chair_changes_title_only_after_start(self):
        self.op('send',body='求助')
        self.reply('chair',dict(action='plan',plan=fixtures.PLAN,title='过早',message='计划'))
        self.assertEqual(next(r['title'] for r in self.snapshot()['rooms'] if r['id']==self.rid),'求助')
        self.op('start',revision=1)
        self.reply('a','初稿')
        self.reply('b','核验')
        self.reply('chair',dict(action='discuss',message='继续',order=['b','a'],title='实验与误差分析'))
        self.assertEqual(next(r['title'] for r in self.snapshot()['rooms'] if r['id']==self.rid),'实验与误差分析')
        self.assertTrue(self.snapshot()['messages'][-1]['body'].startswith('@Gemini'))

    def test_abilities_room_overrides_and_privacy(self):
        agents=api_agents.profiles(dict(codex=dict(specialty='建模'),custom=dict(url='https://example.com/v1',
            label='Qwen',model='org/test-model',specialty='核验')))
        self.op('defaults',config=dict(agents=agents,people=dict(b=dict(provider='codex'))))
        self.rid=self.s.create()
        self.assertEqual(self.view()['config']['people']['b']['specialty'],'建模')
        self.op('members',revision=self.view()['revision'],people=dict(a=dict(specialty='仅限本场'),
                                                          b=dict(provider='custom')))
        self.op('send',body='测试')
        chair=self.get('chair')
        self.assertIn('仅限本场',prompt(chair))
        self.assertNotIn('example.com',prompt(chair))
        self.assertIn('核验',prompt(chair))
        self.assertEqual(self.view()['config']['people']['b']['specialty'],'核验')
        with self.assertRaises(DeskError):
            self.op('members',revision=1,people={})
        self.assertEqual(self.st.snapshot(self.s.create())['seminar']['config']['people']['a']['specialty'],'建模')

    def test_api_agents_work_for_every_role_without_local_tools(self):
        self.op('defaults',config=dict(agents=dict(custom=dict(url='https://example.com/v1',model='qa',label='Qwen')),
            people={k:dict(provider='custom' if k=='b' else 'deepseek',memory=True,commands=True,search=True,
                           history={'client':'all','desk':'all'}) for k in ('chair','a','b','scribe')}))
        self.rid=self.s.create()
        self.op('send',body='筹备私聊')
        clients=Clients(self.st)
        self.addCleanup(clients.close)
        def complete(role,body,side=False):
            job=self.get(role,side=side,record=False)
            for field in ('commands','search','history','codex_memory','gemini_memory'):
                self.assertFalse(job[field])
            reports=[]
            with patch('api_agents.request',return_value={'state':'ready','text':body,
                'usage':dict(prompt_tokens=9,completion_tokens=5)}) as gen:
                summary,answer=clients.generate(job,lambda *a:reports.append(a),threading.Event())
            self.assertEqual(summary,'')
            self.assertEqual(reports[-1][2]['usage']['total'],14)
            self.assertEqual([e['kind'] for e in reports[-1][2]['events']],['start','answer'])
            self.assertFalse(any('text' in e for e in reports[-1][2]['events']))
            sent=gen.call_args.args
            self.assertNotIn('example.com',sent[3])
            self.done(job,answer)
            return sent
        complete('chair',json.dumps(dict(action='plan',message='安排',plan=fixtures.PLAN)))
        self.op('start',revision=1)
        self.op('aside',who='a',body='侧边对话问题',reference=None)
        complete('a','侧边回复',True)
        scribe=complete('scribe','{"seq":1,"note":""}')
        self.assertNotIn('筹备私聊',scribe[3])
        self.assertNotIn('侧边对话问题',scribe[3])
        self.assertEqual(self.view()['recorded'],1)
        self.assertEqual(self.view()['minutes'],[])
        self.assertEqual(complete('b','初稿二')[:3],('custom','https://example.com/v1','qa'))
        self.assertNotIn('侧边对话问题',complete('a','初稿一')[3])
        self.assertNotIn('侧边回复',complete('chair','{"action":"discuss","message":"交叉检查","order":["b","a"]}')[3])

    def test_untrusted_url_and_proposals(self):
        for bad in ['https://u:key@example.org','https://example.org?q=x','https://x.io/../model','http://insecure.example','https://foo:99999','https://x.org/#url']:
            with self.assertRaises(DeskError):
                api_agents.endpoint(bad)
        self.assertEqual(api_agents.endpoint('http://localhost:8000/v1/chat/completions/'),'http://localhost:8000/v1')
        for patch_data in [dict(agents={}),dict(people=dict(a={'provider':'deepseek'}))]:
            with self.assertRaises(DeskError):
                config_patch(self.view()['config'],patch_data,fixtures.MODELS,True)

    def test_expired_token_detected_even_if_local_login_present(self):
        clients=Clients(self.st)
        self.addCleanup(clients.close)
        with patch.object(clients,'signin',return_value='ready'),patch.object(clients,'limits',side_effect=client_error('unable to read rate limits: 401 token expired','codex')):
            clients.check_agent('codex')
            for _ in range(100):
                if clients.checks()['codex']['state']!='checking':
                    break
                time.sleep(.01)
            self.assertEqual(clients.checks()['codex']['state'],'login')
            self.assertNotIn('401',str(clients.checks()))
