"""Bound unattended replies with account readings from local test doubles."""
import threading
import time
from test_pure import DialogueCase, PROFILES, DeskError, Runner
from quota import stop_reason
from store import Store, now


class Stops(DialogueCase):
    def wait(self):
        end=time.monotonic()+6
        while time.monotonic()<end:
            data=self.state()
            if not any(t['state'] in ('running','queued') for t in data['turns']):
                return data
            time.sleep(.01)
        self.fail('did not stop')

    def start(self,read):
        self.called=[]
        def invoke(job,*args):
            self.called.append(job['role'])
            if len(self.called)>20:
                raise AssertionError('runaway loop')
            return '','@'+('gemini' if job['role']=='codex' else 'codex')+' 继续'
        self.runner=Runner(self.st,invoke,read)
        self.addCleanup(self.runner.close)
        self.call('send',body='@codex 开始')

    def test_quota_and_count_first_match_persistence_and_continue(self):
        self.preferences(future=-1,peer_limit=9,quota_stops={'gemini:300':15,'codex:10080':10})
        self.room=self.call('create',title='新讨论',profiles=PROFILES)['room']
        self.st=Store(self.st.root)
        def read(role):
            return [dict(minutes=10080,remaining=72,reset=None),
                    dict(minutes=300,remaining=20-2.5*len(self.called),reset=None)]
        self.start(read)
        data=self.wait()
        self.assertEqual(self.called,['codex','gemini'])
        self.assertEqual(len(data['messages']),3)
        end=data['turns'][-1]
        self.assertEqual(end['state'],'limited')
        self.assertIn('Gemini 5 小时额度剩余 15%',end['error'])
        self.assertEqual(end['attempts'],[])
        self.assertEqual(next(r for r in data['rooms'] if r['id']==self.room)['peer_count'],1)
        self.call('retry',id=end['id'])
        self.assertEqual(self.wait()['turns'][-1]['state'],'limited')
        self.assertEqual(len(self.called),2)
        self.call('stops',value=dict(peer_limit=4,quota_stops={}))
        self.call('retry',id=end['id'])
        self.assertEqual(self.wait()['turns'][-1]['state'],'done')
        self.assertEqual(len(self.called),5)
        self.call('send',body='@gemini 再来')
        self.assertEqual(self.wait()['turns'][-1]['state'],'done')
        self.assertEqual(len(self.called),10)
        self.call('stops',value=None)
        self.call('send',body='@codex 重新启用')
        self.assertEqual(self.wait()['turns'][-1]['state'],'limited')
        self.assertEqual(len(self.called),11)

    def test_failure_does_not_reuse_old_balance(self):
        self.call('stops',value=dict(peer_limit=0,quota_stops={'codex:any':6.5}))
        calls=[]
        def read(role):
            calls.append(role)
            if len(calls)>1:
                raise OSError('private error')
            return [dict(minutes=10080,remaining=82,reset=None)]
        self.start(read)
        data=self.wait()
        self.assertEqual(self.called,['codex','gemini'])
        self.assertEqual(calls,['codex','codex'])
        self.assertIn('未能确认 Codex',data['turns'][-1]['error'])
        self.assertNotIn('private error',str(data))
        self.call('aside',who='gemini',body='单独咨询')
        self.assertEqual(self.wait()['turns'][-1]['state'],'done')
        self.assertEqual(len(self.called),3)

    def test_pause_while_reading_does_not_generate(self):
        self.preferences(peer_limit=0,quota_stops={'gemini:any':12})
        reading,release=threading.Event(),threading.Event()
        def read(role):
            reading.set()
            release.wait(3)
            return [dict(minutes=300,remaining=92,reset=None)]
        self.start(read)
        self.assertTrue(reading.wait(2))
        self.call('pause',value=True)
        release.set()
        self.assertEqual(self.wait()['turns'][-1]['state'],'cancelled')
        self.assertEqual(self.called,['codex'])

    def test_preflight_requires_unchanged_settings(self):
        self.preferences(peer_limit=0,quota_stops={'gemini:300':5})
        self.call('send',body='@codex 问')
        self.st.finish(self.st.claim('codex'),'答')
        before=self.st.claim('gemini')
        self.call('stops',value=dict(peer_limit=0,quota_stops={'gemini:300':50}))
        after=self.st.claim('gemini',(before['preflight'],''))
        self.assertNotEqual(before['preflight'],after['preflight'])
        self.assertEqual(after['quota_stops'],{'gemini:300':50})
        self.call('send',body='@gemini 直接回答')
        self.assertEqual(self.st.claim('gemini',(after['preflight'],'stale'))['peer'],'')

    def test_window_selection_expiry_and_validation(self):
        data={'codex':[dict(minutes=10080,remaining=6.5),dict(minutes=300,remaining=81)]}
        self.assertIn('每周',stop_reason({'codex:any':7},data))
        self.assertEqual(stop_reason({'codex:300':7},data),'')
        self.assertIn('未能确认',stop_reason({'codex:1440':7},data))
        data['codex'][-1]['reset']=now()-1
        self.assertIn('未能确认',stop_reason({'codex:300':7},data))
        for rules in ([],{'both:any':20},{'codex:300':False},{'gemini:300':-1},
                      {'codex:300':100.1},{'gemini:any':float('nan')}):
            with self.assertRaises(DeskError):
                self.call('stops',value=dict(peer_limit=5,quota_stops=rules))
            with self.assertRaises(DeskError):
                self.preferences(quota_stops=rules)
