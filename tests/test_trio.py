"""Trio runs against isolated seminar stores, mock completions and synthetic identities."""
import json
import sqlite3
import threading
import time
import unittest
from unittest.mock import patch
import test_seminar as fixtures
from agents import Stream, client_error, prompt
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

    def test_public_cli_notes_only_for_this_attempt(self):
        self.op('send',body='核对')
        job=self.get('chair')
        start,aid=job['started'],job['attempt']
        sid=self.ids['chair',False]
        events=[dict(at=start+i,kind='start') for i in range(3)]
        events+=[dict(at=start+d,kind=k) for d,k in [(20,'summary'),(40,'note'),(50,'summary')]]
        self.st.progress(job,'核对中',metrics={'events':events,'omitted':1})
        def read():
            with patch('desktop.now',return_value=start+9000):
                return self.op('progress_text',attempt=aid)['entries']
        folder=self.st.root/'Codex'
        self.assertEqual(read(),[])
        self.assertFalse((folder/'thread_history_1.sqlite').exists())
        folder.mkdir(exist_ok=True)
        db=sqlite3.connect(folder/'thread_history_1.sqlite')
        self.addCleanup(db.close)
        db.execute("""CREATE TABLE thread_items (thread_id,turn_id,item_type,created_at_ms,
                       completed_at_ms,rollout_ordinal INTEGER PRIMARY KEY,item_json)""")
        def add(typ,when,turn='now',**payload):
            db.execute('INSERT INTO thread_items VALUES (?,?,?,?,?,NULL,?)',
                       (sid,turn,typ,start+when,start+when,json.dumps(payload)))
        add('userMessage',-10,'old')
        add('reasoning',20,'old',summary=['旧轮次'])
        add('userMessage',1,text='私人提示词')
        add('reasoning',18,summary=['公开摘要','省略的进展'],content=['不可读取'])
        add('agentMessage',39,phase='commentary',text='检查进度')
        add('reasoning',49,summary=['API_KEY=private_test_123'])
        add('agentMessage',50,phase='final_answer',text='不重复回答')
        add('commandExecution',50,text='未公开命令')
        db.commit()
        before=self.snapshot()['turns']
        self.assertEqual({v['index']:v['text'] for v in read()},{3:'公开摘要',4:'检查进度',-1:'省略的进展'})
        self.assertEqual(before,self.snapshot()['turns'])
        self.assertNotIn('检查进度',str(self.snapshot()))
        other=self.s.create()
        self.assertEqual(dispatch(self.st,dict(action='seminar',op='progress_text',room=other,
                                                attempt=aid))['entries'],[])
        with self.assertRaises(DeskError):
            self.op('progress_text',attempt=True)
        self.op('aside',who='chair',body='只在侧边')
        side=self.get('chair',side=True)
        with patch('codex_history.progress_text') as lookup:
            self.assertEqual(self.op('progress_text',attempt=side['attempt'])['entries'],[])
            lookup.assert_not_called()
        add('userMessage',3000,'next')
        db.commit()
        self.assertEqual(read(),[])

    def test_gemini_tool_progress_is_deduplicated_and_display_safe(self):
        self.start()
        stream=Stream(self.get('b'),lambda *a:None)
        for state in ('ACTIVE','ACTIVE','DONE','DONE'):
            stream.gemini(dict(event='step_update',step_update=dict(step_type='tool',step_index=3,
                tool_name='web_search',state=state,tool_info='private payload',text_delta='private text')))
        self.assertEqual([e['kind'] for e in stream.metrics['events']],['web','webDone'])
        self.assertNotIn('private',str(stream.metrics))

    def test_long_seminar_retains_steps_without_history_content(self):
        self.op('send',body='长期任务')
        job=self.get('chair')
        job['history']={'codex':'all'}
        stream=Stream(job,lambda *a:None)
        for i in range(150):
            stream.show('核对中','summary','思考摘要',str(i))
        self.assertEqual(len(stream.metrics['events']),150)
        self.assertNotIn('omitted',stream.metrics)
        self.assertTrue(all('text' not in row for row in stream.metrics['events']))
        for i in range(400):
            stream.show('核对中','web','查阅公开网页')
        self.assertEqual(len(stream.metrics['events']),512)
        self.assertEqual(stream.metrics['omitted'],38)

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

    def room_title(self):
        return next(r['title'] for r in self.snapshot()['rooms'] if r['id']==self.rid)

    def test_chair_names_room_on_confirmation_before_drafts(self):
        self.op('send',body='求助')
        planning=self.reply('chair',dict(action='plan',plan=fixtures.PLAN,title='测量误差',message='计划'))
        self.assertIn('4～8 个字',prompt(planning))
        self.assertEqual(self.room_title(),'求助')
        drafts=self.s._drafts
        def before_dispatch(db,m,*args):
            self.assertEqual(db.execute('SELECT title FROM rooms WHERE id=?',(self.rid,)).fetchone()[0],'测量误差')
            return drafts(db,m,*args)
        with patch.object(self.s,'_drafts',side_effect=before_dispatch):
            self.op('start',revision=1)
        self.assertEqual(self.room_title(),'测量误差')
        self.assertNotIn('pending_title',self.view()['alerts'])
        self.assertFalse(self.st.claim('chair'))
        self.assertEqual([m['seq'] for m in self.snapshot()['messages'] if m['seq']],[1])
        self.reply('a','初稿')
        self.reply('b','核验')
        self.reply('chair',dict(action='discuss',message='继续',order=['b','a'],title='擅自更改'))
        self.assertEqual(self.room_title(),'测量误差')
        self.assertTrue(self.snapshot()['messages'][-1]['body'].startswith('@Gemini'))

    def test_title_follows_last_confirmed_revision(self):
        self.op('send',body='请核实')
        self.reply('chair',dict(action='plan',plan=fixtures.PLAN,title='旧计划名',message='初版'))
        self.op('send',body='改一下范围')
        self.reply('chair',dict(action='plan',plan=dict(title='「误差来源」'),message='修改后'))
        with self.assertRaises(DeskError):
            self.op('start',revision=1)
        self.assertEqual(self.room_title(),'请核实')
        self.op('start',revision=2)
        self.assertEqual(self.room_title(),'误差来源')

    def test_manual_title_and_explicit_rename_take_precedence(self):
        self.plan()
        self.st.control(self.rid,'rename','我选的项目名')
        self.op('start',revision=1)
        self.assertEqual(self.room_title(),'我选的项目名')
        self.reply('a','初稿')
        self.reply('b','核验')
        self.op('send',body='请改名为实验与误差分析')
        self.reply('chair',dict(action='wait',message='已更新名称',title='实验与误差分析'))
        self.assertEqual(self.room_title(),'实验与误差分析')
        self.op('send',body='再修改名称')
        job=self.get('chair')
        self.st.control(self.rid,'rename','最终名称')
        self.done(job,dict(action='wait',message='收到',title='过时的名称'))
        self.assertEqual(self.room_title(),'最终名称')

    def test_short_title_fallback_for_missing_or_unusable_suggestions(self):
        for title in (None,[], '  ', '主题关键词', '试验\x00标题','关于如何评估两种测量方法的重复性与准确性'):
            with self.subTest(title=title):
                self.rid=self.s.create()
                self.op('send',body='请帮我看看')
                self.reply('chair',dict(action='plan',plan=fixtures.PLAN,title=title,message='计划'))
                self.op('start',revision=1)
                self.assertIn('测量',self.room_title())
                self.assertLessEqual(len(self.room_title()),8)
                self.assertEqual(self.get('a')['kind'],'draft')

    def test_new_specialties_upgrade_preferences_only(self):
        config=self.view()['config']
        previous=api_agents.SPECIALTY_HISTORY[0]
        for key,description in previous.items():
            config['agents'][key]['specialty']=description
        config['agents']['codex']['specialty']='我指定的能力'
        config['people']['a']['specialty']='我指定的能力'
        config['people']['b']['specialty']=previous['gemini']
        with self.st.db(True) as db:
            db.execute('UPDATE seminar_preferences SET config=?',(json.dumps(config),))
            db.execute('UPDATE seminars SET config=? WHERE room=?',(json.dumps(config),self.rid))
        newer=self.st.snapshot(self.s.create())['seminar']['config']
        self.assertEqual(self.view()['config'],config)
        self.assertEqual(newer['agents']['codex']['specialty'],'我指定的能力')
        self.assertEqual(newer['people']['a']['specialty'],'我指定的能力')
        self.assertIn('跨领域',newer['people']['b']['specialty'])
        self.assertIn('反例',newer['agents']['deepseek']['specialty'])
        self.assertEqual(newer['agents']['custom']['specialty'],'')
        newer['agents']['custom']['specialty']=previous['custom']
        self.op('defaults',config=newer)
        self.assertEqual(self.st.snapshot(self.s.create())['seminar']['config'],newer)

    def test_44_inherited_specialties_and_explicit_overrides(self):
        config=self.view()['config']
        previous=api_agents.SPECIALTY_HISTORY[1]
        for key,description in previous.items():
            config['agents'][key]['specialty']=description
        config['people']['a'].update(specialty=previous['codex'],search=False)
        config['people']['b']['specialty']='我指定的本场专长'
        config['agents']['custom']['specialty']=api_agents.SPECIALTY_HISTORY[0]['custom']
        with self.st.db(True) as db:
            db.execute('UPDATE seminar_preferences SET config=?',(json.dumps(dict(config,_abilityRevision=1)),))
            db.execute('UPDATE seminars SET config=? WHERE room=?',(json.dumps(config),self.rid))
        newer=self.st.snapshot(self.s.create())['seminar']['config']
        self.assertEqual(self.view()['config'],config)
        for key in previous:
            config['agents'][key]['specialty']=api_agents.DEFAULTS[key]
        config['people']['a']['specialty']=api_agents.DEFAULTS['codex']
        self.assertEqual(newer,config)
        # Re-entering the old text in the new app counts as an explicit choice.
        newer['agents']['codex']['specialty']=newer['people']['a']['specialty']=previous['codex']
        self.op('defaults',config=newer)
        self.assertEqual(self.st.snapshot(self.s.create())['seminar']['config'],newer)

    def test_independent_research_guidance_in_planning_and_discussion(self):
        self.op('send',body='安排文献核查')
        chair=self.reply('chair',dict(action='plan',message='计划',plan=fixtures.PLAN))
        self.op('start',revision=1)
        self.reply('a','初稿一')
        self.reply('b','初稿二')
        for job in (chair,self.get('chair')):
            text=prompt(job)
            self.assertIn('鼓励两位讨论者独立思考、调研',text)
            self.assertIn('各自核对原始来源',text)
            self.assertIn('未获联网授权',text)
        self.assertNotIn('各自核对原始来源',prompt(self.get('scribe')))

    def test_chair_sees_default_strengths_and_custom_can_be_blank(self):
        self.op('send',body='安排验证')
        chair=self.get('chair')
        for engine in ('codex','gemini'):
            self.assertIn(api_agents.DEFAULTS[engine],prompt(chair))
        self.op('defaults',config=dict(agents=dict(custom=dict(model='demo',url='https://example.com/v1')),
                                        people={'b':dict(provider='custom',specialty='')}))
        self.rid=self.s.create()
        self.assertEqual(self.view()['config']['people']['b']['specialty'],'')
        self.op('send',body='研讨')
        self.assertIn('专长为空时按议题需要安排',prompt(self.get('chair')))
        for key in ('deepseek','codex','gemini'):
            with self.assertRaises(DeskError):
                api_agents.profiles({key:{'specialty':''}})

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
