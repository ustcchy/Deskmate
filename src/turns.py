"""One serial queue per participant. Only the desktop process can start a model turn."""
import threading
from store import DeskError,PEER
from clients import Clients
from agents import peer_answer
from quota import Quotas

class Runner:
    def __init__(self,store,invoke=None,read_quota=None):
        self.store=store
        self.clients=Clients() if invoke is None else None
        self.invoke=self.clients.generate if self.clients else invoke
        self.quotas=Quotas(read_quota or self.clients.limits) if self.clients or read_quota else None
        self.running={}
        self.lock=threading.Lock()
        self.closing=False
        self.wake={w:threading.Event() for w in PEER}
        self.store.interrupt_turns()
        self.workers=[threading.Thread(target=self.work,args=(w,),daemon=True) for w in PEER]
        for thread in self.workers:
            thread.start()

    def notify(self,room=None,tid=None):
        with self.lock:
            for job,stop in self.running.values():
                if (room and job['room']==room and (tid is None or job['id']==tid)) or (
                        job.get('peer') and not self.store.still_running(job)):
                    stop.set()
            for wake in self.wake.values():
                wake.set()

    def work(self,who):
        while True:
            self.wake[who].wait()
            self.wake[who].clear()
            while True:
                with self.lock:
                    if self.closing:
                        return
                    job=self.store.claim(who)
                    if not job:
                        break
                    stop=threading.Event()
                    self.running[who]=(job,stop)
                def report(stage,summary='',metrics=None):
                    if not stop.is_set():
                        self.store.progress(job,stage,summary,metrics)
                try:
                    summary,body=self.invoke(job,report,stop)
                    if not stop.is_set():
                        if job['peer']:
                            body=peer_answer(body)
                            self.store.finish(job,body or '',silent=body is None)
                        else:
                            self.store.finish(job,body,summary)
                except Exception as exc:
                    error=str(exc) if isinstance(exc,DeskError) else '调用失败，请检查模型接入后重试。'
                    if not stop.is_set():
                        self.store.finish(job,error=error)
                finally:
                    if self.quotas:
                        self.quotas.completed(who)
                    with self.lock:
                        self.running.pop(who,None)
                        # A completed publication (or failed parallel answer) may
                        # have made a job eligible for the *other* sleeping worker.
                        self.wake[PEER[who]].set()

    def close(self):
        if self.quotas:
            self.quotas.close()
        with self.lock:
            self.closing=True
            for job,stop in self.running.values():
                stop.set()
            for wake in self.wake.values():
                wake.set()
        self.store.interrupt_turns()
        for worker in self.workers:
            worker.join(timeout=2.5)
        if self.clients:
            self.clients.close()
