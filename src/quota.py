"""Read-only account windows. No thread or model turn is started for a quota check."""
from datetime import datetime
import json
import subprocess
import tempfile
import threading

from agents import AGY, client_env
from store import PEER, now


def _window(minutes, remaining, reset):
    if (type(minutes) is not int or not 0<minutes<=525600 or
            type(remaining) not in (int,float) or not 0<=remaining<=100):
        return None
    if type(reset) not in (int,float) or not 0<reset<10**11:
        reset=None
    return dict(minutes=minutes,remaining=round(remaining,6),reset=int(reset*1000) if reset else None)


def windows(role,data):
    """The first client reports percent used, the second a fraction remaining."""
    result=[]
    if role=='codex':
        limits=data.get('rateLimits') or (data.get('rateLimitsByLimitId') or {}).get('codex') or {}
        for key in ('primary','secondary'):
            v=limits.get(key) or {}
            used=v.get('usedPercent')
            if type(used) in (int,float):
                result.append(_window(v.get('windowDurationMins'),100-used,v.get('resetsAt')))
    else:
        if data.get('status')!='SUCCESS':
            return []
        for group in data.get('command',{}).get('data',{}).get('groups',[]):
            for b in group.get('buckets',[]):
                if not b.get('id','').startswith('gemini-'):
                    continue
                period={'5h':300,'weekly':10080,'daily':1440}.get(b.get('window'))
                fraction=b.get('remaining_fraction')
                if type(fraction) not in (int,float):
                    continue
                try:
                    reset=datetime.fromisoformat(b['reset_time'].replace('Z','+00:00')).timestamp()
                except (ValueError,TypeError,KeyError,AttributeError,OverflowError):
                    reset=None
                result.append(_window(period,fraction*100,reset))
    return sorted(filter(None,result),key=lambda w:w['minutes'])


def read_windows(role):
    with tempfile.TemporaryDirectory(prefix='desk-limits-') as cwd:
        if role=='codex':
            from clients import CodexHost
            h=CodexHost()
            try:
                data=h.call('account/rateLimits/read',{'excludeResetCreditDetails':True})
            finally:
                h.close()
        else:
            result=subprocess.run([str(AGY),'usage','--json'],cwd=cwd,env=client_env(),
                                  stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL,check=True,timeout=18)
            data=json.loads(result.stdout)
        return windows(role,data)


class Quotas:
    """Account-wide readings only. Never attribute concurrent activity to the current discussion."""
    def __init__(self,read=read_windows):
        self.read=read
        self.lock=threading.Lock()
        self.cache={who:{} for who in PEER}
        self.closed=False

    def snapshot(self,refresh=False,force=False):
        with self.lock:
            for who,d in self.cache.items():
                if refresh and (force or now()-d.get('checked',0)>=60000):
                    self._schedule(who)
            return {who:dict(d) for who,d in self.cache.items()}

    def completed(self,who):
        # Refresh a previously opened meter. Never block replies on a quota read.
        with self.lock:
            if self.cache[who] and now()-self.cache[who].get('checked',0)>8000:
                self._schedule(who)

    def close(self):
        with self.lock:
            self.closed=True

    def _schedule(self,who):
        d=self.cache[who]
        if self.closed or d.get('busy'):
            return
        d['busy']=True
        try:
            threading.Thread(target=self._poll,args=(who,),daemon=True).start()
        except RuntimeError:
            d.update(busy=False,error=True,checked=now())

    def _poll(self,who):
        try:
            result=self.read(who)
        except Exception:
            result=[]
        at=now()
        with self.lock:
            if self.closed:
                return
            d=self.cache[who]
            d.update(busy=False,checked=at,error=not result)
            if result:
                d.update(at=at,windows=result)
