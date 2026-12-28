"""Deliver new messages directly to each room participant's own CLI session."""
import sqlite3
import threading
from store import DeskError,normalize,provider
from clients import Clients
from agents import peer_answer,Disconnected

RETRY_WAIT=8
from quota import Quotas

class TurnSignal(threading.Event):
    """Cancellation stays independent from a request to check for new group messages."""
    def __init__(self):
        super().__init__()
        self.changed=threading.Event()

class Runner:
    def __init__(self,store,invoke=None,read_quota=None):
        self.store=store
        self.clients=Clients(store) if invoke is None else None
        self.invoke=self.clients.generate if self.clients else invoke
        self.quotas=Quotas(read_quota or self.clients.limits) if self.clients or read_quota else None
        self.running={}
        self.recovering={}
        self.lock=threading.Lock()
        self.closing=threading.Event()
        self.workers={}
        self.store.interrupt_turns()
        self.monitor=None

    def watch_meetings(self):
        # Only one lightweight timer per window. It exits as soon as the last meeting ends.
        with self.lock:
            if not self.monitor and not self.closing.is_set():
                self.monitor=threading.Thread(target=self._watch_meetings,daemon=True)
                self.monitor.start()

    def _watch_meetings(self):
        while not self.closing.is_set():
            try:
                with self.lock:
                    providers=self.store.seminar.live_providers()
                    if not providers:
                        self.monitor=None
                        return
                balances=self.quotas.snapshot(refresh=True,providers=providers) if self.quotas else {}
                for room in self.store.seminar.tick(balances):
                    self.notify(room)
            except (sqlite3.Error,DeskError):
                pass
            self.closing.wait(10)

    def notify(self,room=None):
        room=normalize(room) if room else None
        with self.lock:
            if self.closing.is_set():
                return
            for job,stop in self.running.values():
                if room and room!=job['room']:
                    continue
                if not self.store.still_running(job):
                    stop.set()
                elif job['question'] is None:
                    stop.changed.set()
            # No permanent worker or global backlog. Only start rooms with mail.
            for key in self.store.waiting(room):
                if key not in self.workers:
                    thread=threading.Thread(target=self.work,args=(key,),daemon=True)
                    thread.start()
                    self.workers[key]=thread

    def status(self,room):
        with self.lock:
            return {who+('-side' if private else ''):state
                    for (rid,who,private),state in self.recovering.items() if rid==room}

    def _retry(self,key,exc,delay,writing=False):
        # No message text, raw errors or local paths in the UI.
        label='本机数据库暂不可用' if isinstance(exc,sqlite3.Error) else '本机队列异常'
        with self.lock:
            self.recovering[key]=label+('，正在重新保存回复' if writing else '，正在恢复队列')
        return min(5,delay*2) if delay else .25

    def work(self,key):
        room,who,private=key
        checked=None
        delay=0
        while True:
            try:
                with self.lock:
                    job=None if self.closing.is_set() else self.store.claim(who,checked,room,private)
                    self.recovering.pop(key,None)
                    checked=None
                    if not job:
                        # Atomically hand off to the next send, including a send
                        # that races the final empty read.
                        self.workers.pop(key)
                        return
                    if job.get('held'):
                        continue
                    stop=TurnSignal()
                    self.running[key]=(job,stop)
                delay=0
                try:
                    if 'preflight' in job:
                        try:
                            reason=self.quotas.check(job['quota_stops'],stop) if self.quotas else '无法检查额度，已停止接话。'
                        except Exception:
                            reason='额度检查失败，已停止接话。'
                        if not stop.is_set():
                            checked=(job['preflight'],reason)
                        continue
                    result=self._reply(key,job,stop)
                    if self.clients and result in ('release_group','release_speakers'):
                        self.clients.release_group(room,result=='release_group')
                finally:
                    with self.lock:
                        self.running.pop(key,None)
                self.notify(room)
                if self.quotas:
                    self.quotas.completed(provider(job))
            except Exception as exc:
                delay=self._retry(key,exc,delay)
                self.closing.wait(delay)

    def _reply(self,key,job,stop):
        def report(stage,summary='',metrics=None):
            if not stop.is_set():
                self.store.progress(job,stage,summary,metrics)
        try:
            summary,body=self.invoke(job,report,stop)
            if job.get('study'):
                body=peer_answer(body,True)
                if not body:
                    raise DeskError('助手未提交研讨内容，请手动继续。')
                result=dict(body=body,summary=summary)
            elif job['peer']:
                body=peer_answer(body,job['pure_mode'])
                result=dict(body=body or '',silent=body is None)
            else:
                result=dict(body=body,summary=summary)
        except Exception as exc:
            result=dict(error=str(exc) if isinstance(exc,DeskError) else '调用失败，请检查模型接入后重试。')
            if isinstance(exc,Disconnected) and (job.get('seminar') or (job.get('study') and job['study'].get('retry'))):
                result['disconnected']=True
        # Once sent, retry only the local commit, never the model call.
        delay=0
        while not stop.is_set():
            try:
                committed=self.store.finish(job,**result)
                if committed=='retry':
                    # The worker still owns this slot. Re-enter claim() for fresh budget and deadline checks.
                    stop.wait(RETRY_WAIT)
                return committed
            except Exception as exc:
                if isinstance(exc,DeskError) and not result.get('error'):
                    result={'error':str(exc)}
                    continue
                delay=self._retry(key,exc,delay,True)
            stop.wait(delay)

    def close(self):
        self.closing.set()
        if self.quotas:
            self.quotas.close()
        with self.lock:
            for job,stop in self.running.values():
                stop.set()
            workers=list(self.workers.values())
        if self.monitor:
            self.monitor.join(timeout=2)
        self.store.interrupt_turns()
        for worker in workers:
            worker.join(timeout=2.5)
        if self.clients:
            self.clients.close()
