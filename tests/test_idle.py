"""Virtual clocks for a multi-hour turn. No accounts, network, or real waits."""
from pathlib import Path
import queue
import sys
import threading
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from clients import take,IdleTimer,TIMEOUT,CodexHost,Session
from agents import Stream
from store import DeskError


class IdleTest(unittest.TestCase):
    def setUp(self):
        self.timestamp=0
        clock=patch('time.monotonic',side_effect=lambda:self.timestamp)
        clock.start()
        self.addCleanup(clock.stop)
        with patch('agents.prompt',return_value=''):
            self.stream=Stream(dict(role='codex',profile=dict(model='mock',effort='high')),Mock())
        self.timer=IdleTimer(self.stream)

    def test_gemini_updates_without_payload_logging(self):
        inbox=queue.Queue()
        for i in range(10):
            self.timestamp+=TIMEOUT-1
            msg=dict(event='step_update',step_update=dict(step_index=i,step_type='tool',state='ACTIVE',
                                                          tool_info='PRIVATE'))
            inbox.put(msg)
            self.timer.gemini(take(inbox,self.timer))
        self.assertNotIn('PRIVATE',str(vars(self.timer)))
        self.timestamp+=TIMEOUT-2
        self.timer.gemini(msg)
        self.timer.gemini(dict(event='heartbeat'))
        self.timestamp+=3
        with self.assertRaisesRegex(DeskError,'没有新进展'):
            take(inbox,self.timer)

    def test_replayed_items_and_sparse_usage_do_not_extend_timeout(self):
        item={'id':'one','type':'commandExecution','command':'SECRET'}
        self.timestamp=1
        self.assertTrue(self.timer.item('item/started',item))
        self.timestamp=2
        self.assertFalse(self.timer.item('item/started',item))
        self.assertEqual(self.timer.until,TIMEOUT+1)
        self.assertTrue(self.timer.item('item/completed',item))
        self.timestamp=3
        self.assertFalse(self.timer.item('item/started',item))
        self.assertNotIn('SECRET',str(self.timer.states))
        self.assertEqual(self.timer.until,TIMEOUT+2)
        def update(**kwargs):
            self.timer.gemini(dict(event='step_update',step_update=dict(step_index=3,**kwargs)))
        update(step_type='tool',state='ACTIVE',usage={'input_tokens':6})
        self.timestamp=4
        update(state='ACTIVE')
        update(usage={'input_tokens':6})
        self.assertEqual(self.timer.until,TIMEOUT+3)
        update(usage={'input_tokens':7})
        self.assertEqual(self.timer.until,TIMEOUT+4)

    def test_codex_events_require_correct_turn_and_actual_progress(self):
        session=Session.__new__(Session)
        session.store=Mock()
        session.store.before_prompt.side_effect=lambda j:j
        session.host=Mock()
        session.host.call.return_value=dict(turn=dict(id='current'))
        session.thread='12345678-4321-4321-4321-123456789abc'
        session.native=None
        session.totals={}
        def run(events):
            def receive(timeout):
                self.timestamp+=TIMEOUT-1
                method,tid=next(events)
                return dict(method=method,params=dict(threadId=session.thread,turnId=tid,delta='a',
                    turn=dict(id=tid,status='completed'),item=dict(type='webSearch')))
            session.host.events.get.side_effect=receive
            with patch('clients.codex_turn',return_value=dict(input=[dict(text='')])):
                session.codex(dict(role='codex'),self.stream,threading.Event(),False)
        run(iter([(m,'current') for m in ['item/started','item/agentMessage/delta',
                   'item/reasoning/summaryTextDelta','item/completed','turn/completed']]))
        self.assertTrue(self.stream.done)
        for m,tid in [('item/agentMessage/delta','other'),('error','current')]:
            with self.assertRaisesRegex(DeskError,'没有新进展'):
                run(iter([(m,tid)]*2))

    def test_cancel_disconnect_and_rpc_timeout(self):
        inbox=queue.Queue()
        stop=threading.Event()
        stop.set()
        with self.assertRaisesRegex(DeskError,'已停止'):
            take(inbox,self.timer,stop)
        inbox.put(None)
        with self.assertRaisesRegex(DeskError,'连接中断'):
            take(inbox,self.timer)
        with self.assertRaisesRegex(DeskError,'响应超时'):
            take(inbox,-1)

    def test_latest_progress_remains_visible_and_bounded(self):
        for i in range(150):
            self.stream.show('正在调研','history',str(i))
        self.stream.complete({})
        m=self.stream.report.call_args[0][2]
        self.assertEqual(len(m['events']),40)
        self.assertEqual(m['omitted'],111)
        self.assertEqual(m['events'][0]['label'],'0')
        self.assertEqual(m['events'][-2]['label'],'149')
        self.assertEqual(m['events'][-1]['kind'],'finish')

    def test_command_output_stays_off_event_queue(self):
        host=CodexHost.__new__(CodexHost)
        host.active='mine'
        host.events=queue.Queue()
        host.dispatch(dict(method='item/commandExecution/outputDelta',params=dict(threadId='mine',
                            turnId='this',delta='private raw output')))
        self.assertNotIn('private',str(host.events.get_nowait()))
