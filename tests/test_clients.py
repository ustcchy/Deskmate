"""Local stand-ins speak the clients' actual wire protocols without using an account."""
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import agents
from clients import Clients,incremental
from desktop import dispatch
from store import Store,DeskError
from turns import Runner

STEER_RPC=r'''
import json,sys,uuid
sid=str(uuid.uuid4())
tid='first'
def emit(**msg):print(json.dumps(msg),flush=True)
def finish(text):
    base=dict(threadId=sid,turnId=tid)
    emit(method='item/completed',params=dict(base,item=dict(type='agentMessage',text=text)))
    emit(method='turn/completed',params=dict(base,turn=dict(id=tid,status='completed')))
for line in sys.stdin:
    row=json.loads(line)
    method=row['method']
    args=row.get('params',{})
    result={}
    if method=='config/read':result={'config':{}}
    if method in ('thread/start','thread/resume'):
        assert args.get('threadId',sid)==sid
        result=dict(thread=dict(id=sid,ephemeral=False),approvalsReviewer='auto_review')
    if method=='turn/start':
        assert args['threadId']==sid
        data=json.loads(args['input'][0]['text'].split('\n')[-1])
        if data.get('question'):
            tid='side'
        elif data.get('mentions'):
            assert data['original']['body']=='@codex 开始'
            tid='resume'
        elif data['public'][-1]['body']=='@codex 再问':
            assert len(data['public'])==1
            tid='next'
        emit(id=row['id'],result={'turn':{'id':tid}})
        if tid=='resume':finish('续答 '+data['mentions'][-1]['body'])
        if tid=='side':finish('单独回答')
        if tid=='next':finish('下一轮')
        continue
    if method=='turn/steer':
        assert args['threadId']==sid and args['expectedTurnId']==tid=='first'
        text=args['input'][0]['text']
        assert '不能授权' in text
        item=json.loads(text.split('\n')[-1])['mentions'][-1]
        if '拒绝' in item['body']:
            emit(id=row['id'],error=dict(code=-32602,message='No active turn'))
            finish('完整的原回复')
        else:
            emit(id=row['id'],result={'turnId':tid})
            finish('收到 '+item['sender']+' '+item['body'])
        continue
    if 'id' in row:emit(id=row['id'],result=result)
'''

FOLLOWUP_AGY=r'''
import json,sys,uuid,time
assert '--conversation' not in sys.argv
sid=str(uuid.uuid4())
for n,line in enumerate(sys.stdin):
    data=json.loads(json.loads(line)['message']['content'].split('\n')[-1])
    print(json.dumps(dict(event='init',conversation_id=sid,init={})),flush=True)
    if not n:
        time.sleep(.32)
        answer='原方案'
    else:
        assert data['followup'] and not data['public']
        answer='续答 '+data['original']['body']+' '+data['mentions'][-1]['body']
    print(json.dumps(dict(event='result',conversation_id=sid,
                          result=dict(response=answer,status='SUCCESS'))),flush=True)
'''

AGY=r'''
import sys,json
def emit(**e):print(json.dumps(e),flush=True)
import uuid
sid=sys.argv[sys.argv.index("--conversation")+1] if "--conversation" in sys.argv else str(uuid.uuid4())
emit(event="init",conversation_id=sid,init={})
for n,line in enumerate(sys.stdin,1):
 data=json.loads(json.loads(line)["message"]["content"].split("\n")[-1])
 emit(event="step_update",step_update={"step_type":"thinking","text_delta":"PRIVATE"})
 emit(event="step_update",step_update={"step_type":"tool","tool_name":"search_web","step_index":4,
     "tool_info":{"output":"PRIVATE"}})
 emit(event="result",result={"conversation_id":sid,"status":"SUCCESS","response":"摘要：公开\nreply %s %s"%(n,len(data["public"])),
                            "usage":{"input_tokens":50,"output_tokens":10}})
'''

RPC=r'''
import sys,json,uuid
def emit(**e):print(json.dumps(e),flush=True)
n=0
for l in sys.stdin:
 row=json.loads(l);method=row["method"];p=row.get("params",{});result={}
 if method=="config/read":result={"config":{}}
 if method=="account/rateLimits/read":result={"rateLimits":{"primary":{"windowDurationMins":10080,"usedPercent":12}}}
 if method in ("thread/start","thread/resume"):
  assert p["sandbox"] in ("workspace-write","read-only")
  assert p["approvalsReviewer"]=="auto_review" and p["approvalPolicy"]=="on-request"
  if method=="thread/start":
   assert p["ephemeral"] is False
   sid=str(uuid.uuid4())
  else:
   assert p["excludeTurns"] and "ephemeral" not in p
   sid=p["threadId"]
   n=1
  result={"thread":{"id":sid,"ephemeral":False},"approvalsReviewer":"auto_review"}
 if method=="turn/start":
  n+=1
  assert p["threadId"]==sid
  base={"threadId":sid,"turnId":str(n)}
  emit(method="thread/tokenUsage/updated",params=dict(base,tokenUsage={"total":{
    "inputTokens":100*n,"cachedInputTokens":50*n,"outputTokens":20*n,"reasoningOutputTokens":5*n,"totalTokens":120*n}}))
  emit(method="item/started",params=dict(base,item={"type":"webSearch","query":"PRIVATE"}))
  emit(method="item/completed",params=dict(base,item={"type":"reasoning","content":["PRIVATE"],"summary":["简要说明"]}))
  emit(method="item/completed",params=dict(base,item={"type":"agentMessage","text":"摘要：公开\nresponse "+str(n)}))
  emit(method="turn/completed",params=dict(base,turn={"id":str(n),"status":"completed"}))
  result={"turn":{"id":str(n)}}
 if "id" in row:emit(id=row["id"],result=result)
'''


class ClientTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.st=Store(t.name)
        self.p={k:dict(name=k,model=k,effort='low') for k in ('codex','gemini')}
        self.models={k:[dict(model=k,name=k,levels=['low'])] for k in self.p}
        # These protocol doubles deliberately send the standard summary envelope.
        self.room=self.st.create('测试',profiles=self.p,policy={'mode':'room'},pure_mode=False)[0]
        self.clients=Clients(self.st)
        self.addCleanup(self.clients.close)
        for target,val in [('clients.gemini_command',lambda *args:[sys.executable,'-I','-u','-c',AGY]),
                           ('clients.system_proxy',lambda:{}),('agents.system_proxy',lambda:{})]:
            item=patch(target,new=val)
            item.start()
            self.addCleanup(item.stop)

    def ask(self,text,room=None,side=False,who='gemini'):
        rid=room or self.room
        if side:
            self.st.aside(rid,who,text)
        else:
            self.st.send(rid,'me','@'+who+' '+text,None,trigger=True)
        job=self.st.claim(who)
        summary,body=self.clients.generate(job,lambda *a:self.st.progress(job,*a),threading.Event())
        self.st.finish(job,body,summary)
        return next(t for t in self.st.snapshot(rid)['turns'] if t['id']==job['id'])

    def test_codex_reuses_each_room_cli_and_counts_tokens_by_turn(self):
        import subprocess
        real=subprocess.Popen
        with patch('clients.subprocess.Popen',side_effect=lambda args,**kw:real([sys.executable,'-I','-u','-c',RPC],**kw)) as launch:
            self.assertEqual(self.clients.limits('codex')[0]['remaining'],88)
            self.assertEqual(launch.call_count,1)
            self.assertFalse(self.clients.sessions)
            one=self.ask('a',who='codex')
            first=self.clients.sessions[self.room,'codex','group'].host
            two=self.ask('b',who='codex')
            self.assertIs(first,self.clients.sessions[self.room,'codex','group'].host)
            self.assertEqual(launch.call_count,2)
            other=self.st.create('独立讨论',profiles=self.p,policy={'mode':'room'})[0]
            self.ask('c',who='codex',room=other)
            second=self.clients.sessions[other,'codex','group'].host
            self.assertNotEqual(first.proc.pid,second.proc.pid)
            self.assertEqual(launch.call_count,3)
            self.clients.drop(other)
            self.assertFalse(second.alive())
            self.assertTrue(first.alive())
        for turn in (one,two):
            metrics=turn['attempts'][0]['metrics']
            self.assertEqual(metrics['usage'],dict(input=100,cached=50,output=20,thinking=5,total=120))
            self.assertIn('简要说明',str(metrics))
            self.assertNotIn('PRIVATE',str(metrics))
        self.assertTrue(two['attempts'][0]['metrics']['reused'])

    def live_fixture(self):
        """Run both actual worker loops against isolated CLI protocol doubles."""
        import subprocess
        real=subprocess.Popen
        def launch(args,**kw):
            if args[0]==str(agents.CODEX):
                args=[sys.executable,'-I','-u','-c',STEER_RPC]
            return real(args,**kw)
        mock=patch('clients.subprocess.Popen',side_effect=launch)
        launches=mock.start()
        self.addCleanup(mock.stop)
        self.st.control(self.room,'peer_mode','mention')
        runner=Runner(self.st,read_quota=lambda who:[])
        self.addCleanup(runner.close)
        def send(body,private=False):
            action='aside' if private else 'send'
            return dispatch(self.st,dict(room=self.room,action=action,who='codex',body=body),runner)
        return send,launches

    def wait_for(self,test):
        deadline=time.monotonic()+5
        while time.monotonic()<deadline:
            data=self.st.snapshot(self.room)
            if test(data['turns']):
                return data
            time.sleep(.01)
        self.fail(str([(t['role'],t['state'],t['stage'],t['error']) for t in data['turns']]))

    def test_native_codex_steer_ack_and_no_duplicate_next_turn(self):
        send,launches=self.live_fixture()
        send('@codex 开始')
        self.wait_for(lambda t:t[0]['stage']=='等待模型回复')
        send('@gpt 新要求')
        data=self.wait_for(lambda t:t[0]['state']=='done')
        self.assertEqual(len(data['turns']),1)
        self.assertEqual(data['turns'][0]['mentions'][0]['delivery'],'steer')
        self.assertEqual(data['messages'][-1]['body'],'收到 me @gpt 新要求')
        send('@codex 再问')
        data=self.wait_for(lambda t:len(t)==2 and t[-1]['state']=='done')
        self.assertEqual(data['messages'][-1]['body'],'下一轮')
        self.assertEqual(launches.call_count,1)

    def test_stuck_cli_does_not_block_codex_in_another_room(self):
        send,launches=self.live_fixture()
        first=self.room
        self.st.set_recipient('codex')
        send('等一条补充')
        self.wait_for(lambda t:t[0]['stage']=='等待模型回复')
        self.room=self.st.create('下一间',profiles=self.p,policy={'mode':'room'},peer_mode='off')[0]
        send('@codex 再问')
        other=self.wait_for(lambda t:t[0]['state']=='done')
        self.assertEqual(other['messages'][-1]['body'],'下一轮')
        self.assertEqual(launches.call_count,2)
        self.room=first
        self.assertEqual(self.st.snapshot(first)['turns'][0]['state'],'running')
        send('这里是第一间的普通补充')
        data=self.wait_for(lambda t:t[0]['state']=='done')
        self.assertEqual(data['messages'][-1]['body'],'收到 me 这里是第一间的普通补充')
        self.assertEqual(len(data['turns']),1)
        self.assertEqual(launches.call_count,2)

    def test_group_and_side_have_independent_codex_processes(self):
        send,launches=self.live_fixture()
        send('@codex 开始')
        self.wait_for(lambda t:t[0]['stage']=='等待模型回复')
        send('私下问问',private=True)
        data=self.wait_for(lambda t:len(t)==2 and t[1]['state']=='done')
        self.assertEqual(data['turns'][1]['reply'],'单独回答')
        self.assertEqual(data['turns'][0]['state'],'running')
        self.assertEqual(launches.call_count,2)
        send('@codex 完成群聊')
        data=self.wait_for(lambda t:t[0]['state']=='done')
        self.assertNotIn('单独回答',str(data['messages']))
        self.assertNotIn('私下问问',str(data['messages']))
        self.assertEqual(data['messages'][-1]['body'],'收到 me @codex 完成群聊')

    def test_ordinary_peer_answer_steers_active_codex_in_auto_mode(self):
        send,_=self.live_fixture()
        self.st.control(self.room,'peer_mode','auto')
        send('@codex 开始')
        self.wait_for(lambda t:t[0]['stage']=='等待模型回复')
        send('@gemini 提个建议')
        data=self.wait_for(lambda t:t[0]['state']=='done')
        self.assertEqual(data['turns'][0]['mentions'][0]['delivery'],'steer')
        self.assertTrue(any(m['body'].startswith('收到 gemini reply') for m in data['messages']))
        self.assertEqual(len([t for t in data['turns'] if t['role']=='codex']),1)

    def test_published_gemini_message_steers_active_codex(self):
        command=[sys.executable,'-I','-u','-c',AGY.replace('reply %s %s','@codex 提醒 %s %s')]
        with patch('clients.gemini_command',return_value=command):
            send,_=self.live_fixture()
            send('@codex 开始')
            self.wait_for(lambda t:t[0]['stage']=='等待模型回复')
            send('@gemini 提醒对方')
            data=self.wait_for(lambda t:t[0]['state']=='done')
            self.assertEqual(data['turns'][0]['mentions'][0]['delivery'],'steer')
            self.assertIn('收到 gemini @codex 提醒',data['messages'][-1]['body'])

    def test_rejected_codex_steer_preserves_answer_and_follows_up_once(self):
        send,launches=self.live_fixture()
        send('@codex 开始')
        self.wait_for(lambda t:t[0]['stage']=='等待模型回复')
        send('@codex 模拟拒绝')
        data=self.wait_for(lambda t:len(t)==2 and t[-1]['state']=='done')
        self.assertEqual([a['state'] for t in data['turns'] for a in t['attempts']],['done','done'])
        self.assertEqual(data['messages'][-2]['body'],'完整的原回复')
        self.assertEqual(data['messages'][-1]['body'],'续答 @codex 模拟拒绝')
        self.assertEqual(len(data['messages']),4)
        self.assertTrue(data['turns'][-1]['attempts'][0]['metrics']['reused'])
        self.assertEqual(launches.call_count,1)

    def test_gemini_waits_for_original_then_uses_same_session(self):
        command=[sys.executable,'-I','-u','-c',FOLLOWUP_AGY]
        with patch('clients.gemini_command',return_value=command):
            send,launches=self.live_fixture()
            send('@gemini 预算')
            self.wait_for(lambda t:t[0]['stage']=='等待模型回复')
            send('@gemini 一万元')
            data=self.wait_for(lambda t:len(t)==2 and t[-1]['state']=='done')
            self.assertEqual(len(data['messages']),4)
            self.assertEqual(data['messages'][-2]['body'],'原方案')
            self.assertEqual(data['messages'][-1]['body'],'续答 @gemini 预算 @gemini 一万元')
            self.assertEqual(data['turns'][1]['mentions'][0]['delivery'],'next')
            self.assertEqual(launches.call_count,1)
            with self.st.db() as db:
                ids=[x[0] for x in db.execute('SELECT native FROM session_history')]
            self.assertEqual(ids,[ids[0],ids[0]])

    def test_reuse_separate_rooms_and_side_chat(self):
        a=self.ask('first')
        b=self.ask('second')
        self.assertFalse(a['attempts'][0]['metrics']['reused'])
        self.assertTrue(b['attempts'][0]['metrics']['reused'])
        self.assertNotIn('PRIVATE',str(a))
        private=self.ask('secret',side=True)
        self.assertFalse(private['attempts'][0]['metrics']['reused'])
        self.assertTrue(self.ask('secret again',side=True)['attempts'][0]['metrics']['reused'])
        c=self.ask('third')
        self.assertEqual(self.st.snapshot(self.room)['messages'][-1]['body'],'reply 3 1')
        self.assertTrue(c['attempts'][0]['metrics']['reused'])
        room=self.st.create('另一个讨论',profiles=self.p)[0]
        self.assertFalse(self.ask('different room',room)['attempts'][0]['metrics']['reused'])
        self.assertEqual(len(self.clients.sessions),3)
        self.clients.drop(self.room)
        self.assertEqual(len(self.clients.sessions),1)

    def test_pure_toggle_preserves_both_threads_and_verbatim_first_line(self):
        import subprocess
        real=subprocess.Popen
        def launch(args,**kw):
            if args[0]==str(agents.CODEX):
                args=[sys.executable,'-I','-u','-c',RPC]
            return real(args,**kw)
        self.st.control(self.room,'peer_mode','off')
        with patch('clients.subprocess.Popen',side_effect=launch):
            for index,pure in enumerate((False,True,False)):
                self.st.control(self.room,'pure_mode',pure)
                for who in ('codex','gemini'):
                    turn=self.ask('hello',who=who)
                    body=self.st.snapshot(self.room)['messages'][-1]['body']
                    self.assertEqual(body.startswith('摘要：公开\n'),pure)
                    self.assertEqual(turn['summary'],'' if pure else '公开')
                    self.assertEqual(turn['attempts'][-1]['pure_mode'],pure)
                    self.assertEqual(turn['attempts'][-1]['metrics']['reused'],index>0)
            with self.st.db() as db:
                self.assertEqual(db.execute('SELECT count(DISTINCT native) FROM session_history').fetchone()[0],2)

    def test_edited_blocked_and_pending_replies_never_carry_forward(self):
        self.st.control(self.room,'policy',{'mode':'review'})
        a=self.ask('x')
        self.st.control(self.room,'approve','released only',a['answer'])
        b=self.ask('y')
        self.assertFalse(b['attempts'][0]['metrics']['reused'])
        self.st.control(self.room,'block',mid=b['answer'])
        c=self.ask('z')
        self.assertFalse(c['attempts'][0]['metrics']['reused'])
        self.assertFalse(self.ask('q')['attempts'][0]['metrics']['reused'])

    def test_scoped_defaults_archive_and_permission_transition(self):
        self.ask('first')
        dispatch(self.st,dict(action='preferences',profiles=self.p,future=2,theme='dark',
                              search=False,commands=False,recipient='gemini'),models=self.models)
        old=self.st.snapshot(self.room)
        self.assertFalse(old['defaults']['search'])
        self.assertEqual(old['rooms'][0]['policy'],'room')
        self.assertTrue(self.ask('second')['attempts'][0]['metrics']['restored'])
        self.st.control(self.room,'permissions',{'search':True,'commands':None})
        self.st.send(self.room,'me','third',None,trigger=True)
        job=self.st.claim('gemini')
        self.assertTrue(job['search'])
        self.assertFalse(job['commands'])
        self.assertNotIn('执行命令，遵守',agents.prompt(job))
        self.st.finish(job,'完成')
        self.st.control(self.room,'archive',True)
        saved=Store(self.st.root).snapshot(self.room)
        self.assertTrue(saved['rooms'][0]['archived'])
        self.assertEqual(saved['defaults']['theme'],'dark')
        self.assertEqual(len([t for t in saved['turns'] if not t['peer']]),3)
        self.assertTrue(all(t['state']=='cancelled' for t in saved['turns'] if t['peer']))
        self.st.control(self.room,'archive',False)
        self.assertFalse(self.st.snapshot(self.room)['rooms'][0]['archived'])
        with self.assertRaises(DeskError):
            self.st.control(self.room,'permissions',{'search':True,'commands':'no'})

    def test_command_flags_never_auto_accept_everything(self):
        for enabled in [True,False]:
            with patch('agents.agy_executable',return_value='/mock/agy'):
                args=agents.gemini_command(self.p['gemini'],enabled,enabled)
            self.assertIn('--sandbox',args)
            self.assertEqual(args[args.index('--mode')+1],'auto')
            self.assertNotIn('--dangerously-skip-permissions',args)
            permissions=json.loads(args[args.index('--settings')+1])['permissions']
            self.assertEqual('command(*)' in permissions['deny'],not enabled)
            self.assertNotIn('command(*)',permissions['allow'])
            self.assertEqual('read_url(*)' in permissions['allow'],enabled)

    def test_close_and_restart_restore_native_history_and_only_send_new_messages(self):
        self.ask('public question')
        self.ask('secret-side',side=True)
        self.clients.close()
        self.st=Store(self.st.root)
        self.clients=Clients(self.st)
        self.addCleanup(self.clients.close)
        c=self.ask('continue after quit')
        m=c['attempts'][0]['metrics']
        self.assertTrue(m['reused'] and m['restored'])
        self.assertIn('已恢复上次的 Gemini 会话',str(m))
        self.assertEqual(self.st.snapshot(self.room)['messages'][-1]['body'],'reply 1 1')
        self.st.aside(self.room,'gemini','continue side')
        job=self.st.claim('gemini')
        self.assertEqual(job['context']['private'][0]['question'],'secret-side')
        self.assertNotIn('secret-side',str(job['context']['public']))
        self.assertNotIn(self.room,agents.prompt(job))

    def test_saved_codex_restart_and_summary_only(self):
        import subprocess
        real=subprocess.Popen
        def invoke(args,**kw):
            self.assertEqual(kw['env']['CODEX_HOME'],str((self.st.root/'Codex').resolve()))
            return real([sys.executable,'-I','-u','-c',RPC],**kw)
        with patch('clients.subprocess.Popen',side_effect=invoke):
            self.ask('before',who='codex')
            key=(self.room,'codex','group')
            first=self.clients.sessions[key]
            (first.work/'task-state.json').write_text('{"value":"file-only"}')
            self.clients.close()
            self.st=Store(self.st.root)
            self.clients=Clients(self.st)
            self.addCleanup(self.clients.close)
            turn=self.ask('after',who='codex')
            second=self.clients.sessions[key]
            self.assertEqual(first.native,second.native)
            self.assertEqual(first.work,second.work)
            self.assertTrue(turn['attempts'][0]['metrics']['restored'])
            self.assertEqual(turn['attempts'][0]['metrics']['usage']['total'],120)
            data=str(self.st.snapshot(self.room))
            for private in ('PRIVATE','file-only',first.native,first.work.name):
                self.assertNotIn(private,data)

    def test_same_conversation_for_direct_mention_silence_and_resume(self):
        self.st.control(self.room,'peer_mode','mention')
        self.ask('从这里开始')
        key=(self.room,'gemini','group')
        session=self.clients.sessions[key]
        saved=session.native
        path=session.work/'task-state.json'
        path.write_text('{"example":42}')
        self.st.send(self.room,'me','@codex 到你',None,trigger=True)
        self.st.finish(self.st.claim('codex'),'@gemini 请核对')
        job=self.st.claim('gemini')
        self.assertEqual(job['peer'],'mention')
        self.assertEqual(job['previous']['native'],saved)
        self.clients.generate(job,lambda *a:None,threading.Event())
        self.st.finish(job,silent=True)
        self.assertIs(session,self.clients.sessions[key])
        self.assertTrue(self.ask('接着聊')['attempts'][0]['metrics']['reused'])
        for op in ('pause','archive'):
            self.st.control(self.room,op,True)
            self.clients.drop(self.room)
            self.st.control(self.room,op,False)
            self.st.control(self.room,'policy',dict(mode='room'))
            turn=self.ask('恢复')
            self.assertTrue(turn['attempts'][0]['metrics']['restored'])
            self.assertEqual(self.clients.sessions[key].native,saved)
            self.assertEqual((self.clients.sessions[key].work/path.name).read_text(),path.read_text())

    def test_both_clients_stay_in_their_group_sessions_when_speakers_change(self):
        import subprocess
        real=subprocess.Popen
        def launch(args,**kw):
            if args[0]==str(agents.CODEX):
                args=[sys.executable,'-I','-u','-c',RPC]
            return real(args,**kw)
        self.st.control(self.room,'permissions',dict(search=False,commands=True))
        with patch('clients.subprocess.Popen',side_effect=launch) as launches:
            self.st.send(self.room,'me','@all 开始',None,trigger=True)
            first={}
            for role,kind,answer in [('codex','','我先走'),('gemini','','准备好了'),
                                     ('codex','review','@gemini 请继续'),('gemini','mention','@codex 轮到你了'),
                                     ('codex','mention',None)]:
                job=self.st.claim(role)
                self.assertEqual(job['peer'],kind)
                if role=='gemini' and not kind:
                    self.assertEqual(job['context']['public'][-1]['body'],'我先走')
                    self.assertEqual(len(self.st.snapshot(self.room)['turns']),2)
                self.clients.generate(job,lambda *a:None,threading.Event())
                session=self.clients.sessions[(self.room,role,'group')]
                if not kind:
                    first[role]=session
                    (session.work/'task-state.json').write_text(role)
                else:
                    self.assertIs(first[role],session)
                    self.assertEqual(job['previous']['native'],session.native)
                    self.assertEqual((session.work/'task-state.json').read_text(),role)
                self.st.finish(job,answer or '',silent=answer is None)
            self.assertNotEqual(first['codex'].work,first['gemini'].work)
            self.assertEqual(launches.call_count,2)

    def test_interrupt_before_answer_and_resume(self):
        self.ask('测试')
        key=(self.room,'gemini','group')
        saved=self.clients.sessions[key].native
        self.st.send(self.room,'me','@gemini 第二个问题',None,trigger=True)
        job=self.st.claim('gemini')
        self.st.record_session(job,saved,{})
        self.st.control(self.room,'pause',True)
        self.clients.drop(self.room)
        self.st.control(self.room,'pause',False)
        self.st.send(self.room,'me','@gemini 再说一遍',None,trigger=True)
        latest=self.st.claim('gemini')
        next_turn=incremental(latest,latest['previous'])
        self.assertTrue(next_turn['interrupted'])
        self.assertIn('上一轮已中止',agents.prompt(next_turn))
        self.clients.generate(latest,lambda *a:None,threading.Event())
        self.assertEqual(saved,self.clients.sessions[key].native)

    def test_private_workspaces_and_id_boundaries(self):
        self.ask('群聊')
        group=self.clients.sessions[(self.room,'gemini','group')]
        self.ask('单独咨询',side=True)
        side=self.clients.sessions[(self.room,'gemini','side')]
        self.assertNotEqual(group.work,side.work)
        self.assertNotEqual(group.native,side.native)
        self.st.send(self.room,'me','@codex 你好',None,trigger=True)
        job=self.st.claim('codex')
        with self.assertRaises(DeskError):
            self.st.record_session(job,group.native,{})
        self.assertNotIn(group.native,str(job))
        self.assertNotIn(side.native,str(job))

    def test_workspace_accounting_and_delete_only_by_recorded_id(self):
        from clients import storage_size,workspace
        self.ask('存档')
        old=self.clients.sessions[(self.room,'gemini','group')]
        root=self.st.root
        outside=root/'keep'
        outside.write_bytes(b'untouched')
        (old.work/'state').write_bytes(b'abc')
        (old.work/'alias').symlink_to(outside)
        self.assertEqual(storage_size(root,self.st.workspace_names(self.room)),3)
        with self.assertRaises(DeskError):
            workspace(root,'../keep',True)
        with self.assertRaises(DeskError):
            dispatch(self.st,dict(room=self.room,action='delete',value='其他'))
        self.assertTrue(old.work.exists())
        self.clients.drop(self.room)
        with patch('clients.agy_executable',return_value='/mock/agy'),patch('clients.subprocess.run') as clean:
            answer=dispatch(self.st,dict(room=self.room,action='delete',value='测试'))
            self.assertFalse(answer['cleanupFailed'])
            self.assertEqual(clean.call_args.args[0][1:],['conversations','clean','--yes',old.native])
        self.assertEqual(outside.read_bytes(),b'untouched')
        self.assertFalse(old.work.exists())
        with self.st.db() as db:
            for table in ['workspaces','session_history']:
                self.assertEqual(db.execute('SELECT count(*) FROM '+table).fetchone()[0],0)

    def test_restore_fails_closed_on_different_conversation(self):
        self.ask('one')
        self.clients.drop(self.room)
        wrong=AGY.replace('if "--conversation" in sys.argv','if False')
        with patch('clients.gemini_command',return_value=[sys.executable,'-I','-u','-c',wrong]):
            with self.assertRaisesRegex(DeskError,'编号不匹配'):
                self.ask('two')
        self.assertEqual(len(self.st.snapshot(self.room)['messages']),3)

    def test_proxy_applies_on_first_launch(self):
        raw='  HTTPSEnable : 1\n  HTTPSProxy : 127.0.0.1\n  HTTPSPort : 8080\n'
        with patch('agents._proxy_cache',(None,{})),patch('agents.subprocess.check_output',return_value=raw):
            self.assertEqual(self.original_proxy()['HTTPS_PROXY'],'http://127.0.0.1:8080')

    original_proxy=staticmethod(agents.system_proxy)

