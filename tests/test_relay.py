"""Private temporary tests. No cloud client, live database, or graphical actions."""
import contextlib
import concurrent.futures
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import socket
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
SRC=Path(os.environ.get('TEST_APP_SOURCE',str(ROOT/'src')))
sys.path.insert(0,str(SRC))
sys.dont_write_bytecode=True
import bridge
from store import Store,DeskError,normalize
from desktop import dispatch

class Client:
    def __init__(self,role,folder):
        self.child=subprocess.Popen(['/usr/bin/python3','-I',str(SRC/'desk.py'),'--home',str(folder),'mcp',role,'--no-open'],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        self.n=0
        self.modern=role=='codex'
    def close(self):
        self.child.stdin.close()
        self.child.wait(timeout=5)
        self.child.stdout.close()
        err=self.child.stderr.read()
        self.child.stderr.close()
        assert not err,err[:100]
    def request(self,method,params=None,notify=False):
        self.n+=1
        arg=params or {}
        if self.modern:arg['_meta']={'io.modelcontextprotocol/protocolVersion':'2026-07-28'}
        data={'jsonrpc':'2.0','method':method,'params':arg}
        if not notify:data['id']=self.n
        self.child.stdin.write(json.dumps(data)+'\n')
        self.child.stdin.flush()
        if notify:return
        reply=json.loads(self.child.stdout.readline())
        assert reply['id']==self.n
        result=reply['result']
        if self.modern:assert result.get('resultType')=='complete'
        return result
    def call(self,action,ok=True,**fields):
        r=self.request('tools/call',{'name':'public_chat','arguments':dict(action=action,**fields)})
        body=json.loads(r['content'][0]['text'])
        assert r.get('isError') != ok,body
        return body

class Relaying(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory(prefix='desk-test-')
        self.addCleanup(self.folder.cleanup)
        self.path=Path(self.folder.name)
        self.store=Store(self.path)
        self.rid=self.store.create('单独讨论')[0]
        for t in ('codex','gemini'):self.store.join(self.rid,t)
    def client(self,role):
        client=Client(role,self.path)
        self.addCleanup(client.close)
        return client
    def test_two_client_schemas_and_read_privacy(self):
        c,g=self.client('codex'),self.client('gemini')
        hello=c.request('server/discover')
        self.assertEqual((hello['ttlMs'],hello['cacheScope']),(0,'private'))
        self.assertEqual(g.request('initialize',{'protocolVersion':'2025-06-18'})['protocolVersion'],'2025-06-18')
        g.request('notifications/initialized',notify=True)
        self.assertEqual(g.request('ping'),{})
        for cli in (g,c):
            tools=cli.request('tools/list')
            self.assertEqual(len(tools['tools']),1)
            self.assertEqual(tools['tools'][0]['name'],'public_chat')
            cli.call('list',False)
            cli.call('read',False,room='invalid')
            cli.call('new',False,room=self.rid)
            cli.call('new',False,message='x',sender='me')
            cli.call('reply',False,room=self.rid,message='x',target='me')
        init=c.call('new',title='本地名称',message='原始未处理草稿')
        room=init['room']
        self.assertEqual(init['post']['status'],'pending')
        self.assertFalse(init['peer_joined'])
        self.assertNotIn('http',str(init))
        g.call('read',False,room=room)
        g.call('reply',False,room=room,message='未加入')
        result=g.call('join',room=room)
        for text in ('原始未处理草稿','本地名称',self.rid):self.assertNotIn(text,str(result))
        self.assertEqual(result['messages'],[])
        self.store.control(room,'approve','用户删减后的公开问题',init['post']['id'])
        seen=g.call('read',room=room)
        self.assertEqual(seen['messages'][0]['body'],'用户删减后的公开问题')
        self.assertEqual(seen['messages'][0]['edited_by_user'],1)
        self.assertNotIn('原始未处理草稿',str(seen))
        self.assertEqual(g.call('read',room=room)['messages'],[])
        self.assertEqual(g.call('read',room=room,after=0)['messages'],seen['messages'])
        answer=g.call('reply',room=room,message='应该拦下',request_id='x')
        self.store.control(room,'block',mid=answer['post']['id'])
        self.assertNotIn('应该拦下',str(c.call('read',room=room,after=0)))
        self.assertEqual(g.call('reply',room=room,message='应该拦下',request_id='x')['post']['status'],'blocked')
        g.call('reply',False,room=room,message='另一条',request_id='x')
        self.assertTrue(c.call('open',room=room)['peer_joined'])
        self.assertEqual(len(self.store.snapshot(normalize(room))['messages']),2)
    def test_delivery_order_by_release(self):
        a=self.store.send(self.rid,'codex','a','gemini')
        b=self.store.send(self.rid,'codex','b','gemini')
        self.store.control(self.rid,'approve',mid=b['id'])
        self.assertRaises(DeskError,self.store.receive,self.rid,'gemini',1)
        self.assertEqual(self.store.receive(self.rid,'gemini')['messages'][0]['body'],'b')
        self.store.control(self.rid,'approve',mid=a['id'])
        self.assertEqual(self.store.receive(self.rid,'gemini')['messages'][0]['body'],'a')
        self.assertEqual([m['body'] for m in self.store.receive(self.rid,'gemini',0)['messages']],['b','a'])
        with self.assertRaises(DeskError):self.store.control(self.rid,'approve',mid=a['id'])
    def test_receipt_and_longpoll(self):
        with concurrent.futures.ThreadPoolExecutor() as pool:
            mine=self.store.send(self.rid,'gemini','my question','codex')
            self.store.control(self.rid,'approve',mid=mine['id'])
            waiting=pool.submit(self.store.receive,self.rid,'gemini',None,4)
            time.sleep(.16)
            draft=self.store.send(self.rid,'codex','approved later','gemini')
            time.sleep(.47)
            self.assertFalse(waiting.done())
            self.store.control(self.rid,'approve',mid=draft['id'])
            self.assertEqual(waiting.result(timeout=1.5)['messages'][-1]['body'],'approved later')
            w=pool.submit(self.store.receive,self.rid,'gemini',None,4)
            time.sleep(.12)
            self.store.control(self.rid,'pause',True)
            self.store.control(self.rid,'pause',False)
            with self.assertRaises(DeskError):w.result(timeout=1.3)
    def test_private_files(self):
        self.assertEqual(self.path.stat().st_mode&0o777,0o700)
        self.assertEqual((self.path/'discussions.sqlite3').stat().st_mode&0o777,0o600)
        self.assertFalse((self.path/'server.json').exists())
    def test_open_focus_only_once(self):
        def show(room):self.store.focus(room)
        r=bridge.call(self.store,'codex',dict(action='new',title='focus handle'),show)
        self.assertEqual(normalize(r['room']),dispatch(self.store,{'action':'sync','take_focus':True})['focus'])
        self.assertFalse(dispatch(self.store,{'action':'sync','take_focus':True})['focus'])
        bridge.call(self.store,'codex',dict(action='open',room=r['room']),show)
        self.assertFalse(dispatch(self.store,{'action':'sync','take_focus':False})['focus'])
        self.assertEqual(normalize(r['room']),dispatch(self.store,{'action':'sync','take_focus':True})['focus'])
    def test_approval_quota_and_sensitive(self):
        self.store.control(self.rid,'allow',True)
        private=self.store.send(self.rid,'gemini','API_KEY=TEST_ONLY_DEMO_123456','codex')
        self.assertEqual(private['status'],'pending')
        self.assertTrue(self.store.snapshot(self.rid)['messages'][0]['sensitive'])
        def publish(n):
            return self.store.send(self.rid,'gemini',str(n),'codex','id'+str(n))
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            replies=list(pool.map(publish,range(12)))
        self.assertEqual(sum(r['status']=='sent' for r in replies),6)
        self.assertEqual(self.store.room_info(self.rid,'gemini')['paused'],False)
        self.assertEqual(self.store.snapshot(self.rid)['rooms'][0]['free_posts'],0)
        self.assertNotIn('TEST_ONLY',str(self.store.receive(self.rid,'codex')))
        self.assertEqual(len(self.store.receive(self.rid,'codex',after=0)['messages']),6)
        self.assertEqual(self.store.snapshot(self.rid)['rooms'][0]['pending'],7)
        self.store.control(self.rid,'allow',True)
        self.store.control(self.rid,'pause',True)
        with self.assertRaises(DeskError):self.store.control(self.rid,'approve',mid=private['id'])
        with self.assertRaises(DeskError):self.store.join(self.rid,'gemini')
        with self.assertRaises(DeskError):self.store.receive(self.rid,'gemini')
        with self.assertRaises(DeskError):self.store.send(self.rid,'me','test','codex')
        self.store.control(self.rid,'pause',False)
        self.assertEqual(self.store.snapshot(self.rid)['rooms'][0]['free_posts'],0)
    def test_expired_permission_requires_review(self):
        self.store.control(self.rid,'allow',True)
        with patch('store.now',return_value=int(time.time()*1000)+601000):
            self.assertEqual(self.store.snapshot(self.rid)['rooms'][0]['free_posts'],0)
            result=self.store.send(self.rid,'gemini','expired permission','codex')
            self.assertEqual(result['status'],'pending')
    def test_message_limits_and_paging(self):
        for args in [(-1,0),(False,0),(0,46),(0,-1),(0,'1')]:
            with self.assertRaises(DeskError):self.store.receive(self.rid,'gemini',*args)
        for body in ['','\n','a'*16001,'\ud811','\x00']:
            with self.assertRaises(DeskError):self.store.send(self.rid,'me',body,'both')
        for i in range(3):self.store.send(self.rid,'me','测'*16000,'both')
        page=self.store.receive(self.rid,'gemini')
        self.assertTrue(page['more'])
        self.assertEqual(page['cursor'],1)
        page=self.store.receive(self.rid,'gemini',after=1)
        self.assertEqual(page['cursor'],2)
        self.assertFalse(self.store.receive(self.rid,'gemini')['more'])
    def test_dedup_and_foreign_keys(self):
        def same(_):
            return self.store.send(self.rid,'me','abc','both','stable')
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            ids=[x['id'] for x in pool.map(same,range(18))]
        self.assertEqual(len(set(ids)),1)
        r2,_=self.store.create('other')
        self.store.focus(self.rid)
        with self.assertRaises(DeskError):self.store.control(self.rid,'delete','other')
        self.store.control(self.rid,'delete','单独讨论')
        with self.store.db() as db:
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0],'ok')
            self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())
            self.assertEqual(db.execute('SELECT count(*) FROM messages').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT count(*) FROM participants').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT id FROM rooms').fetchone()[0],r2)
        self.assertEqual(self.store.take_focus(),'')
    def test_no_network_and_no_unexpected_action(self):
        with patch.object(socket,'socket',side_effect=AssertionError('unexpected network')):
            with patch.object(subprocess,'Popen',side_effect=AssertionError('unexpected shell')):
                dispatch(self.store,dict(action='send',room=self.rid,body='试一下',target='both'))
                self.store.receive(self.rid,'codex')
                dispatch(self.store,dict(action='sync',room=self.rid,take_focus=True))
                for action in ('execute','export','copy','open_url','unlock','user_files'):
                    with self.assertRaises(DeskError):dispatch(self.store,dict(action=action))
    def test_modern_bad_protocol(self):
        data={'jsonrpc':'2.0','id':14,'method':'server/discover','params':{'_meta':{'io.modelcontextprotocol/protocolVersion':'2050-10-10'}}}
        self.assertEqual(bridge.rpc(data,'codex',None,None)['error']['code'],-32022)

if __name__=='__main__':unittest.main(verbosity=2)
