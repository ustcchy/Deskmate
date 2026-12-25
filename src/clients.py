"""Persistent local client transports. Only stdio, no listening port or session resume from disk."""
import json
import queue
import re
import subprocess
import tempfile
import threading
import time

from agents import (CODEX, Stream, client_env, codex_turn, explain_error, gemini_command,
                    gemini_payload, split_answer, system_proxy, terminate, token_usage)
from store import DeskError, now
from releases import VERSION

TIMEOUT=660


def take(inbox,deadline,stop=None):
    while time.monotonic()<deadline:
        if stop and stop.is_set():
            raise DeskError('已停止。')
        try:
            msg=inbox.get(timeout=.15)
        except queue.Empty:
            continue
        if msg is None:
            raise DeskError('客户端连接中断，请重试。')
        return msg
    raise DeskError('等待客户端响应超时，请重试。')


class Pipe:
    def __init__(self,command):
        self.tmp=tempfile.TemporaryDirectory(prefix='desk-session-')
        self.work=self.tmp.name
        self.proxy=system_proxy()
        self.out_lock=threading.Lock()
        self.closed=False
        self.events=queue.Queue()
        self.proc=subprocess.Popen(command,cwd=self.work,env=client_env(),stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,start_new_session=True)
        self.reader=threading.Thread(target=self._read,daemon=True)
        self.reader.start()

    def alive(self):
        return not self.closed and self.proc.poll() is None and self.reader.is_alive()

    def write(self,msg):
        payload=(json.dumps(msg,separators=(',',':'),ensure_ascii=False)+'\n').encode()
        try:
            with self.out_lock:
                self.proc.stdin.write(payload)
                self.proc.stdin.flush()
        except (ValueError,OSError):
            raise DeskError('客户端已退出，请重试。')

    def _read(self):
        try:
            while True:
                line=self.proc.stdout.readline(4*1024*1024+1)
                if not line or len(line)>4*1024*1024:
                    break
                try:
                    msg=json.loads(line)
                except (ValueError,UnicodeError):
                    continue
                if isinstance(msg,dict):
                    self.dispatch(msg)
        except (OSError,ValueError,DeskError):
            pass
        finally:
            self.eof()

    def dispatch(self,msg):
        self.events.put(msg)

    def eof(self):
        self.events.put(None)

    def close(self):
        if self.closed:
            return
        self.closed=True
        terminate(self.proc)
        self.reader.join(timeout=1)
        self.proc.stdin.close()
        self.proc.stdout.close()
        self.tmp.cleanup()


class CodexHost(Pipe):
    """One app-server, separate ephemeral threads. Account reads can run during a turn."""
    def __init__(self,search=True,commands=True):
        self.lock=threading.Lock()
        self.pending={}
        self.seq=0
        self.active=None
        command=[str(CODEX),'app-server','--listen','stdio://','--enable','respect_system_proxy',
                 '-c','project_doc_max_bytes=0','-c','web_search='+('"live"' if search else '"disabled"')]
        for k in ('apps','plugins','hooks','memories','multi_agent_v2','browser_use','computer_use',
                  'multi_agent','image_generation','in_app_browser','in_app_local_automation'):
            command.extend(['--disable',k])
        for k in ('shell_tool','unified_exec'):
            command.extend(['--enable' if commands else '--disable',k])
        # Don't attach MCP clients configured for other windows to these discussions.
        from pathlib import Path
        try:
            config=(Path.home()/'.codex/config.toml').read_text()
            for name in set(re.findall(r'^\s*\[mcp_servers\.([a-zA-Z0-9_-]+)[.\]]',config,re.M)):
                command+=['-c','mcp_servers.'+name+'.enabled=false']
        except OSError:
            pass
        super().__init__(command)
        try:
            self.call('initialize',{'clientInfo':dict(name='tongzhuo',title='Tongzhuo',version=VERSION)})
            self.write(dict(method='initialized'))
            config=self.call('config/read',{'includeLayers':False})['config']
            self.mcp={k:{'enabled':False} for k in (config.get('mcp_servers') or {})}
        except Exception:
            self.close()
            raise

    def dispatch(self,msg):
        if 'id' in msg:
            if 'method' in msg:
                # Auto review happens inside the client. Never silently grant a manual request.
                if msg['method'] in ('item/commandExecution/requestApproval','item/fileChange/requestApproval'):
                    self.write({'id':msg['id'],'result':{'decision':'decline'}})
                    self.events.put({'method':'manualApproval','params':msg.get('params',{})})
                else:
                    self.write({'id':msg['id'],'error':{'code':-32601,'message':'Unsupported request'}})
            else:
                with self.lock:
                    q=self.pending.get(msg['id'])
                    if q:
                        q.put(msg)
        elif self.active and msg.get('method') in (
                'turn/started','turn/completed','item/started','item/completed','error',
                'thread/tokenUsage/updated','item/agentMessage/delta','item/reasoning/summaryTextDelta'):
            if (msg.get('params') or {}).get('threadId')==self.active:
                self.events.put(msg)

    def eof(self):
        super().eof()
        with self.lock:
            for inbox in self.pending.values():
                inbox.put(None)

    def call(self,method,params,timeout=20,stop=None):
        inbox=queue.Queue()
        with self.lock:
            self.seq+=1
            key=self.seq
            self.pending[key]=inbox
        try:
            self.write(dict(id=key,method=method,params=params))
            msg=take(inbox,time.monotonic()+timeout,stop)
            if 'error' in msg:
                raise DeskError(explain_error(str(msg['error']),'codex'))
            return msg.get('result') or {}
        finally:
            with self.lock:
                self.pending.pop(key,None)

    def forget(self,method,params):
        with self.lock:
            self.seq+=1
            key=self.seq
        try:
            self.write(dict(id=key,method=method,params=params))
        except DeskError:
            pass

    def start(self,model,search,commands,stop=None,cwd=None):
        cfg={'web_search':'live' if search else 'disabled','project_doc_max_bytes':0,
             'mcp_servers':self.mcp}
        result=self.call('thread/start',dict(model=model,ephemeral=True,cwd=cwd or self.work,
                         approvalPolicy='on-request',approvalsReviewer='auto_review',
                         sandbox='workspace-write' if commands else 'read-only',config=cfg),timeout=45,stop=stop)
        thread=result['thread']
        if commands and result.get('approvalsReviewer') not in ('auto_review','guardian_subagent'):
            raise DeskError('Codex 未启用自动审批，请关闭执行命令后重试。')
        if not thread.get('ephemeral') or result.get('model',model)!=model:
            raise DeskError('Codex 的型号或临时会话设置不匹配。')
        return thread['id']



def incremental(job,previous):
    """Skip history already resident in the same, still-authorized conversation."""
    if not previous or job['upto']<previous['upto'] or job['id']<=previous['id']:
        return job
    own=job.get('released',{}).get(previous['attempt'])
    silent=job.get('peer') and job.get('previousSilent')==previous['attempt']
    if job['question'] is None and not own and not silent:
        # An unconfirmed, blocked, or edited draft cannot remain in the model's context.
        return job
    if job['question'] is not None and job.get('previousSide')!=previous['attempt']:
        return job
    data=dict(job['context'])
    data['public']=[m for seq,m in zip(job['sequences'],data['public'])
                    if seq>previous['upto'] and seq!=own]
    if 'private' in data:
        data['private']=[]
    return dict(job,context=data,continuing=True)


def codex_counts(obj):
    return token_usage({k:obj.get(v) for k,v in (
        ('input_tokens','inputTokens'),('output_tokens','outputTokens'),('total_tokens','totalTokens'),
        ('cached_input_tokens','cachedInputTokens'),('reasoning_output_tokens','reasoningOutputTokens'))})


def session_key(job):
    scope='side' if job['question'] is not None else 'peer' if job.get('peer') else 'group'
    return job['room'],job['role'],scope


class Session:
    def __init__(self,job,host=None):
        self.host=host
        self.thread=None
        self.prev=None
        self.profile=job['profile']
        self.permissions=(job['search'],job['commands'])
        self.proxy=system_proxy()
        self.key=session_key(job)
        self.totals={}
        self.tmp=None
        self.pipe=None

    def usable(self,job):
        client=self.host or self.pipe
        return (self.profile==job['profile'] and self.permissions==(job['search'],job['commands'])
                and client and client.alive() and self.proxy==system_proxy())

    def close(self):
        if self.pipe:
            self.pipe.close()
        if self.thread and self.host.alive():
            self.host.forget('thread/unsubscribe',{'threadId':self.thread})
        if self.tmp:
            self.tmp.cleanup()

    def run(self,job,report,stop):
        stream=Stream(job,report)
        stream.metrics['reused']=bool(self.prev)
        stream.metrics['proxy']=self.proxy.get('HTTPS_PROXY','')
        if self.prev:
            stream.metrics['ready']=now()
            stream.show('复用会话','reuse','已复用本次讨论的会话')
        else:
            stream.show('正在连接客户端','connect','启动会话')
            recent=len(job['context']['public'])-(1 if job['question'] is None else 0)
            pairs=len(job['context'].get('private',[]))
            if recent>0 or pairs:
                label='从同桌载入 '+str(recent)+' 条群聊记录'
                if pairs:
                    label+='和 '+str(pairs)+' 组侧边问答'
                stream.show('正在载入上下文','history',label)
        if self.host:
            self.codex(job,stream,stop)
        else:
            if not self.pipe:
                self.pipe=Pipe(gemini_command(self.profile,*self.permissions))
            self.pipe.write(gemini_payload(job))
            deadline=time.monotonic()+TIMEOUT
            while True:
                msg=take(self.pipe.events,deadline,stop)
                stream.gemini(msg)
                if msg.get('event')=='result':
                    break
        if not stream.done or not stream.output.strip():
            raise DeskError(explain_error(stream.error,job['role']))
        self.prev={k:job[k] for k in ('id','upto','attempt')}
        return split_answer(stream.output)

    def codex(self,job,stream,stop):
        host=self.host
        if not self.thread:
            self.tmp=tempfile.TemporaryDirectory(prefix='desk-codex-')
            self.thread=host.start(self.profile['model'],*self.permissions,stop=stop,cwd=self.tmp.name)
            stream.codex({'type':'thread.started'})
        else:
            stream.thread_started=True
        # The Codex worker serializes turns. Discard any late notification for a different turn.
        host.active=self.thread
        tid=None
        try:
            reply=host.call('turn/start',codex_turn(job,self.thread),timeout=45,stop=stop)
            tid=reply['turn']['id']
            stream.codex({'type':'turn.started'})
            deadline=time.monotonic()+TIMEOUT
            notes=set()
            while True:
                event=take(host.events,deadline,stop)
                method=event['method']
                p=event.get('params') or {}
                turn=p.get('turn') or {}
                if p.get('threadId')!=self.thread or (p.get('turnId') or turn.get('id') or tid)!=tid:
                    continue
                if method=='thread/tokenUsage/updated':
                    sample=p.get('tokenUsage') or {}
                    total=codex_counts(sample.get('total') or {})
                    if total and all(v>=self.totals.get(k,0) for k,v in total.items()):
                        counted={k:v-self.totals.get(k,0) for k,v in total.items()}
                    else:
                        counted=codex_counts(sample.get('last') or {})
                    if counted:
                        stream.metrics['usage']=counted
                        stream.show('正在处理问题')
                    if total:
                        self.latest=total
                elif method=='item/started':
                    typ=p['item'].get('type')
                    if typ=='webSearch':
                        stream.show('正在联网搜索','web','搜索公开网页')
                    elif typ=='commandExecution':
                        stream.show('正在执行命令','command','执行命令')
                elif method=='item/agentMessage/delta':
                    stream.metrics.setdefault('firstPublic',now())
                    stream.metrics['outputChars']=stream.metrics.get('outputChars',0)+len(p.get('delta',''))
                    stream.show('正在生成答复')
                elif method=='item/completed':
                    item=p['item']
                    typ=item.get('type')
                    if typ=='agentMessage':
                        stream.codex(dict(type='item.completed',item=dict(type='agent_message',
                                     text=item.get('text'),phase=item.get('phase'))))
                    elif typ=='reasoning':
                        for text in item.get('summary') or []:
                            if isinstance(text,str) and text.strip() and text not in notes:
                                notes.add(text)
                                stream.show('正在处理问题','summary','思考摘要',text)
                    elif typ=='webSearch':
                        stream.show('正在处理问题','webDone','网页搜索结束')
                    elif typ=='commandExecution':
                        label='命令已完成' if item.get('status')=='completed' else '命令未完成'
                        stream.show('正在处理问题','commandDone',label)
                elif method=='manualApproval':
                    stream.show('等待模型回复','review','需要人工授权，已拒绝执行')
                elif method=='error':
                    if p.get('willRetry'):
                        stream.show('正在重连','retry','客户端正在重试')
                    else:
                        stream.error=str(p.get('error',''))[:2048]
                elif method=='turn/completed':
                    stream.done=turn.get('status')=='completed'
                    if not stream.done:
                        stream.error=str(turn.get('error') or stream.error)[:2048]
                    if stream.metrics['usage']:
                        stream.metrics['settled']=True
                    self.totals=getattr(self,'latest',self.totals)
                    stream.complete(None)
                    break
        finally:
            host.active=None
            if tid and not stream.done:
                host.forget('turn/interrupt',{'threadId':self.thread,'turnId':tid})


class Clients:
    """Only idle sessions are pooled. A running session belongs to its role's worker."""
    def __init__(self):
        self.lock=threading.Lock()
        self.host_lock=threading.Lock()
        self.hosts={}
        self.sessions={}
        self.closed=False
        self.epochs={}

    def host(self,search=True,commands=True,for_turn=False):
        key=search,commands
        with self.host_lock:
            if self.closed:
                raise DeskError('已退出。')
            h=self.hosts.get(key)
            if not h or not h.alive() or (for_turn and h.proxy!=system_proxy()):
                if h:
                    h.close()
                self.hosts[key]=h=CodexHost(search,commands)
            return h

    def limits(self,role):
        from quota import read_windows,windows
        if role=='codex':
            return windows(role,self.host().call('account/rateLimits/read',{'excludeResetCreditDetails':True}))
        return read_windows(role)

    def generate(self,job,report,stop):
        key=session_key(job)
        with self.lock:
            if self.closed or stop.is_set():
                raise DeskError('已停止。')
            session=self.sessions.pop(key,None)
            epoch=self.epochs.get(key[0],0)
        try:
            if session and session.usable(job):
                job=incremental(job,session.prev)
            if not job.get('continuing'):
                if session:
                    session.close()
                    session=None
                host=self.host(job['search'],job['commands'],for_turn=True) if job['role']=='codex' else None
                session=Session(job,host)
            answer=session.run(job,report,stop)
            with self.lock:
                if not self.closed and not stop.is_set() and self.epochs.get(key[0],0)==epoch:
                    self.sessions[key]=session
                    session=None
            return answer
        finally:
            if session:
                session.close()

    def drop(self,room=None):
        with self.lock:
            if room:
                self.epochs[room]=self.epochs.get(room,0)+1
            stale=[self.sessions.pop(k) for k in list(self.sessions) if not room or k[0]==room]
        for session in stale:
            session.close()

    def close(self):
        self.closed=True
        self.drop()
        with self.host_lock:
            for host in self.hosts.values():
                host.close()
            self.hosts.clear()
