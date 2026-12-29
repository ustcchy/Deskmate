"""Read-only account windows. No thread or model turn is started for a quota check."""
from datetime import datetime
import json
import subprocess
import tempfile
import threading
import time

from agents import agy_executable, client_env
from store import DEFAULT_DIR, LABELS, PEER, now


def stop_reason(rules,readings):
    """Use reported account balances, including activity outside this discussion."""
    names={'any':'任一窗口','300':'5 小时','1440':'每日','10080':'每周'}
    for key,threshold in rules.items():
        role,period=key.split(':')
        label=LABELS[role]+' '+names[period]
        rows=[w for w in readings.get(role,()) if period=='any' or str(w['minutes'])==period]
        if not rows or any(w.get('reset') and w['reset']<=now() for w in rows):
            return '未能确认 '+label+' 的最新额度，已停止接话。请检查登录、网络或所选窗口。'
        lowest=min(rows,key=lambda w:w['remaining'])
        if lowest['remaining']<=threshold:
            window=names.get(str(lowest['minutes']),str(lowest['minutes'])+' 分钟')
            return f"{LABELS[role]} {window}额度剩余 {lowest['remaining']:g}%，已达到 {threshold:g}% 停止线。"
    return ''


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


def read_windows(role,root=DEFAULT_DIR):
    with tempfile.TemporaryDirectory(prefix='desk-limits-') as cwd:
        if role=='codex':
            from clients import CodexHost
            h=CodexHost(root=root)
            try:
                data=h.call('account/rateLimits/read',{'excludeResetCreditDetails':True})
            finally:
                h.close()
        else:
            result=subprocess.run([str(agy_executable()),'usage','--json'],cwd=cwd,env=client_env(),
                                  stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL,check=True,timeout=18,
                                  creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            data=json.loads(result.stdout)
        return windows(role,data)


class Quotas:
    """Account-wide readings only. Never attribute concurrent activity to the current discussion."""
    def __init__(self,read=read_windows):
        self.read=read
        self.lock=threading.Lock()
        self.changed=threading.Condition(self.lock)
        self.started={}
        self.cache={who:{} for who in PEER}
        self.closed=False

    def snapshot(self,refresh=False,force=False,providers=None):
        with self.lock:
            for who,d in self.cache.items():
                if refresh and (providers is None or who in providers) and (force or now()-d.get('checked',0)>=60000):
                    self._schedule(who)
            return {who:dict(d) for who,d in self.cache.items()}

    def completed(self,who):
        # Refresh a previously opened meter. Never block replies on a quota read.
        with self.lock:
            if who in self.cache and self.cache[who] and now()-self.cache[who].get('checked',0)>8000:
                self._schedule(who)

    def check(self,rules,stop):
        """Refresh only selected accounts in parallel. Never trust an old successful cache."""
        since=time.monotonic()
        pending={k.split(':')[0] for k in rules}
        results={}
        with self.changed:
            while pending and not self.closed and not stop.is_set():
                for who in tuple(pending):
                    d=self.cache[who]
                    if d.get('busy'):
                        continue
                    if self.started.get(who,0)<since:
                        self._schedule(who)
                        continue
                    if not d.get('error'):
                        results[who]=d.get('windows',[])
                    pending.remove(who)
                left=since+24-time.monotonic()
                if not pending or left<=0:
                    break
                self.changed.wait(min(left,.15))
        return stop_reason(rules,results)

    def close(self):
        with self.changed:
            self.closed=True
            self.changed.notify_all()

    def _schedule(self,who):
        d=self.cache[who]
        if self.closed or d.get('busy'):
            return
        self.started[who]=time.monotonic()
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
            self.changed.notify_all()
