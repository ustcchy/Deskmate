"""Local stand-ins speak the clients' actual wire protocols without using an account."""
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import agents
from clients import Clients,incremental
from desktop import dispatch
from store import Store,DeskError

AGY=r'''
import sys,json
def emit(**e):print(json.dumps(e),flush=True)
emit(event="init",init={})
for n,line in enumerate(sys.stdin,1):
 data=json.loads(json.loads(line)["message"]["content"].split("\n")[-1])
 emit(event="step_update",step_update={"step_type":"thinking","text_delta":"PRIVATE"})
 emit(event="step_update",step_update={"step_type":"tool","tool_name":"search_web","step_index":4,
     "tool_info":{"output":"PRIVATE"}})
 emit(event="result",result={"status":"SUCCESS","response":"摘要：公开\nreply %s %s"%(n,len(data["public"])),
                            "usage":{"input_tokens":50,"output_tokens":10}})
'''

RPC=r'''
import sys,json
def emit(**e):print(json.dumps(e),flush=True)
n=0
for l in sys.stdin:
 row=json.loads(l);method=row["method"];p=row.get("params",{});result={}
 if method=="config/read":result={"config":{}}
 if method=="account/rateLimits/read":result={"rateLimits":{"primary":{"windowDurationMins":10080,"usedPercent":12}}}
 if method=="thread/start":
  assert p["ephemeral"] and p["sandbox"]=="workspace-write"
  assert p["approvalsReviewer"]=="auto_review" and p["approvalPolicy"]=="on-request"
  result={"thread":{"id":"A","ephemeral":True},"approvalsReviewer":"auto_review"}
 if method=="turn/start":
  n+=1
  assert p["threadId"]=="A"
  base={"threadId":"A","turnId":str(n)}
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
        self.room=self.st.create('测试',profiles=self.p,policy={'mode':'room'})[0]
        self.clients=Clients()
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

    def test_codex_app_server_multiplex_and_token_deltas(self):
        import subprocess
        real=subprocess.Popen
        with patch('clients.subprocess.Popen',side_effect=lambda args,**kw:real([sys.executable,'-I','-u','-c',RPC],**kw)) as launch:
            self.assertEqual(self.clients.limits('codex')[0]['remaining'],88)
            one=self.ask('a',who='codex')
            two=self.ask('b',who='codex')
            self.assertEqual(launch.call_count,1)
        for turn in (one,two):
            metrics=turn['attempts'][0]['metrics']
            self.assertEqual(metrics['usage'],dict(input=100,cached=50,output=20,thinking=5,total=120))
            self.assertIn('简要说明',str(metrics))
            self.assertNotIn('PRIVATE',str(metrics))
        self.assertTrue(two['attempts'][0]['metrics']['reused'])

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
        self.assertFalse(self.ask('second')['attempts'][0]['metrics']['reused'])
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
            args=agents.gemini_command(self.p['gemini'],enabled,enabled)
            self.assertIn('--sandbox',args)
            self.assertEqual(args[args.index('--mode')+1],'auto')
            self.assertNotIn('--dangerously-skip-permissions',args)
            permissions=json.loads(args[args.index('--settings')+1])['permissions']
            self.assertEqual('command(*)' in permissions['deny'],not enabled)
            self.assertNotIn('command(*)',permissions['allow'])
            self.assertEqual('read_url(*)' in permissions['allow'],enabled)

    def test_close_and_restart_only_restore_deliberately_shared_history(self):
        self.ask('public question')
        self.ask('secret-side',side=True)
        self.clients.close()
        self.st=Store(self.st.root)
        self.clients=Clients()
        self.addCleanup(self.clients.close)
        c=self.ask('continue after quit')
        m=c['attempts'][0]['metrics']
        self.assertFalse(m['reused'])
        self.assertIn('载入 2 条群聊记录',str(m))
        self.assertEqual(self.st.snapshot(self.room)['messages'][-1]['body'],'reply 1 3')
        self.st.aside(self.room,'gemini','continue side')
        job=self.st.claim('gemini')
        self.assertEqual(job['context']['private'][0]['question'],'secret-side')
        self.assertNotIn('secret-side',str(job['context']['public']))
        self.assertNotIn(self.room,agents.prompt(job))

    def test_proxy_applies_on_first_launch(self):
        raw='  HTTPSEnable : 1\n  HTTPSProxy : 127.0.0.1\n  HTTPSPort : 8080\n'
        with patch('agents._proxy_cache',(None,{})),patch('agents.subprocess.check_output',return_value=raw):
            self.assertEqual(self.original_proxy()['HTTPS_PROXY'],'http://127.0.0.1:8080')

    original_proxy=staticmethod(agents.system_proxy)

