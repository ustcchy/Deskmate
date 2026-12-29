"""Private line-oriented IPC for the native window."""
import json
import os
import subprocess
import sys
import releases
import updater
import codex_history
import seminar_history
from store import DeskError, clean, MAX_BODY, now
from agents import select_agy, catalog, validate, system_proxy
from turns import Runner
from clients import storage_size,remove_saved,codex_home

def tools_seen(root):
    values={}
    try:
        epoch=(root/'installed.json').stat().st_mtime_ns
        for role in ('codex','gemini'):
            file=root/('listed-'+role)
            if file.is_file() and not file.is_symlink() and file.stat().st_mtime_ns>=epoch:
                values[role]=int(file.stat().st_mtime*1000)
    except OSError:
        pass
    return values

def show(st,room):
    bundle=st.root/'同桌.app'
    if not (bundle/'Contents/MacOS/Tongzhuo').is_file():
        raise DeskError('请先打开 Trio。')
    st.focus(room)
    subprocess.run(['/usr/bin/open',str(bundle)],stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=8,
                   close_fds=True,check=True,
                   env={'HOME':os.path.expanduser('~'),'PATH':'/usr/bin:/bin','LANG':'en_US.UTF-8'})

def public_progress(st,room,attempt):
    """UI-only. Resolve IDs in the active database, never through a model tool."""
    if type(attempt) is not int or not 0<attempt<2**63:
        raise DeskError('请选择本场研讨的发言。')
    with st.db() as db:
        row=db.execute("""SELECT h.native,a.started,a.ended,a.profile,a.metrics
            FROM attempts a JOIN turns t ON t.id=a.turn JOIN seminar_tasks s ON s.turn=t.id
            JOIN session_history h ON h.attempt=a.id
            WHERE t.room=? AND a.id=? AND t.question IS NULL AND s.kind!='side'""",(room,attempt)).fetchone()
    if not row or json.loads(row[3]).get('provider')!='codex':
        return []
    metrics=json.loads(row[4])
    try:
        return codex_history.progress_text(codex_home(st.root),row[0],row[1],row[2] or now(),
                                           metrics.get('events',[]),metrics.get('omitted',0))
    except DeskError:
        # An expired or unavailable CLI session must not break the local timeline.
        return []


def dispatch(st,p,runner=None,models=None):
    if not isinstance(p,dict):
        raise DeskError('请求格式有误。')
    act=p.get('action')
    if os.name=='nt' and act=='windows-key':
        from windows_api import key_action
        return key_action(p)
    if os.name=='nt' and act=='windows-picker':
        from windows_runtime import picker_hint
        return dict(path=picker_hint(p.get('provider')))
    if os.name=='nt' and act=='windows-select':
        from windows_runtime import select
        select(p.get('provider'),p.get('path'),p.get('digest',''))
        return dict(ok=True)
    if act=='select_agy':
        select_agy(p.get('path'))
        return dict(ok=True)
    room=p.get('room','')
    if not isinstance(room,str):
        raise DeskError('请选择一个讨论。')
    if p.get('app_ref') is not None:
        raise DeskError('已停用手动引用。请在设置中选择 Codex 项目历史范围。')
    def notify(rid=room):
        if runner:
            runner.notify(rid)
    if act=='seminar':
        meeting=st.seminar
        if models:
            meeting.models=models
        op=p.get('op')
        if op=='progress_text':
            return dict(entries=public_progress(st,room,p.get('attempt')))
        if op=='select':
            meeting.select(p.get('mode'),room)
        elif op in ('check_agent','login_agent'):
            if not runner or not runner.clients:
                raise DeskError('请在 Trio 应用中检查连接。')
            runner.clients.check_agent(p.get('provider'),p.get('base',''),p.get('model',''),op=='login_agent')
        elif op=='members':
            meeting.members(room,p.get('revision'),p.get('people'))
        elif op=='check_gemini':
            if not runner or not runner.clients:
                raise DeskError('请在 Trio 应用中检查 Antigravity 连接。')
            runner.clients.check_gemini()
        elif op=='history_choices':
            return {'choices':seminar_history.choices(p.get('source'),st.root,room)}
        elif op=='defaults':
            meeting.defaults(p.get('config'))
        elif op=='create':
            return {'room':meeting.create()}
        else:
            result={}
            if op=='set_history':
                meeting.set_history(room,p.get('revision'),p.get('people'))
            elif op=='send':
                result['id']=meeting.send(room,p.get('body'),p.get('nonce'),p.get('refs'))
            elif op=='aside':
                result['id']=meeting.aside(room,p.get('who'),p.get('body'),p.get('reference'))
            elif op=='start':
                meeting.start(room,p.get('revision'))
            elif op=='decide':
                meeting.decide(room,p.get('revision'),p.get('allow'))
            elif op in ('stop','resume','retry'):
                meeting.operate(room,op,p.get('id'))
            else:
                raise DeskError('未知的研讨操作。')
            notify()
            if runner and op in ('start','resume'):
                runner.watch_meetings()
            if runner and runner.clients and op=='stop':
                runner.clients.drop(room)
            return dict(result,ok=True)
        return {'ok':True}
    if act=='sync':
        selected=st.take_focus() if p.get('take_focus') is True else ''
        out=st.snapshot(selected or room,0 if selected else p.get('known'),p.get('incremental') is True)
        out['seminarOnly']=True
        if runner and runner.clients and hasattr(runner.clients,'checks'):
            out['agentChecks']=runner.clients.checks()
        out['installed']=(st.root/'installed.json').is_file()
        out['appVersion']=releases.PRODUCT_VERSION
        out['packageVersion']=releases.VERSION
        out['preview']=releases.PREVIEW
        if runner and runner.clients and getattr(runner.clients,'gemini_check',None):
            out['geminiCheck']=runner.clients.gemini_check
        out['seen']=tools_seen(st.root) if out['installed'] else {}
        out['focus']=selected
        out['queues']=runner.status(selected or room) if runner else {}
        out['catalog']=models or catalog()
        if p.get('network') is True:
            out['proxy']=system_proxy().get('HTTPS_PROXY','')
            out['login']=runner.clients.signin() if runner and runner.clients else 'demo'
        if p.get('stats') is True and (selected or room) and (p.get('measure') is True or
                'turns' in out and not any(t['state']=='running' for t in out['turns'])):
            try:
                out['workBytes']=storage_size(st.root,st.workspace_names(selected or room))
            except (DeskError,OSError):
                out['workBytes']=None
        if runner and runner.quotas:
            refresh=p.get('stats') is True
            rid=selected or room
            providers=None
            if refresh and any(r['id']==rid and r['seminar_state'] for r in out['rooms']):
                providers=st.seminar.stats_providers(rid)
            out['quotas']=runner.quotas.snapshot(refresh=refresh,force=p.get('refresh') is True,providers=providers)
        return out
    if act=='codex_projects':
        return {'projects':codex_history.projects()}
    if act=='codex_login':
        if not runner or not runner.clients:
            raise DeskError('请在 Trio 应用中登录。')
        return {'login':runner.clients.signin(start=p.get('start') is True)}
    if act=='preferences':
        st.set_preferences(p,validate(p.get('profiles'),models or catalog(),allow_pair=False))
        notify(None)
        return {'ok':True}
    if act=='theme':
        st.set_theme(p.get('value'))
        return {'ok':True}
    if act=='create':
        profiles=validate(p.get('profiles'),models or catalog())
        body=clean(p['body'],MAX_BODY) if p.get('body') else None
        rid,_=st.create(p.get('title'),body=body,profiles=profiles,policy=p.get('policy'),
                        default_recipient=p.get('default_recipient'),peer_mode=p.get('peer_mode'),
                        pure_mode=p.get('pure_mode'),peer_limit=p.get('peer_limit'),
                        quota_stops=p.get('quota_stops'),
                        codex_memory=p.get('codex_memory'),gemini_memory=p.get('gemini_memory'),
                        codex_history=p.get('codex_history'))
        if body:
            notify(rid)
        return {'room':rid}
    if act=='configure':
        st.configure(room,validate(p.get('profiles'),models or catalog()))
        return {'ok':True}
    if act=='recipient':
        st.set_recipient(p.get('value'),p.get('seat_room'))
        return {'ok':True}
    if act=='send':
        body=clean(p.get('body'),MAX_BODY)
        item=st.send(room,'me',body,None,p.get('nonce'),trigger=True)
        notify()
        return {'id':item['id']}
    if act=='find_messages':
        return {'hits':st.find_messages(p.get('query'),p.get('only_marks',False))}
    if act=='summary_source':
        return st.research.summary(room,p.get('ids'))
    if act=='save_summary':
        return st.research.summary(room,p.get('ids'),clean(p.get('body'),60000,'整理结果'))
    if act=='bookmark':
        if 'category' not in p:
            raise DeskError('请选择摘记分类。')
        st.research.mark(room,p.get('id'),p['category'],p.get('note',''))
        return {'ok':True}
    if act=='study':
        if p.get('op')=='revise':
            st.research.revise(room,p.get('id'),p.get('last'),p.get('agenda'))
            return {'ok':True}
        if p.get('op')=='start':
            result={'id':st.research.start(room,p)}
        else:
            st.research.action(room,p.get('id'),p.get('op'),p.get('minutes'),p.get('supplement'),p.get('last'))
            result={'ok':True}
        notify()
        return result
    if act=='aside':
        tid=st.aside(room,p.get('who'),p.get('body'),p.get('reference'))
        notify()
        return {'id':tid}
    if act=='resume_peer':
        st.resume_peer(room,p.get('id'))
        notify()
        return {'ok':True}
    if act in ('cancel','retry'):
        st.change_turn(room,p.get('id'),act=='retry')
        notify()
        return {'ok':True}
    if act=='defaults':
        st.restore_defaults()
        return {'ok':True}
    if act in ('rename','pause','allow','policy','pin','approve','block','delete','archive',
               'permissions','peer_mode','codex_memory','gemini_memory','codex_history','pure_mode','peer_limit','stops'):
        removed=st.control(room,act,p.get('value'),p.get('id'))
        if act in ('approve','block','archive','peer_mode','delete','pause'):
            notify()
        if runner and runner.clients and (act=='delete' or (act in ('pause','archive') and p.get('value'))):
            runner.clients.drop(room)
        if act=='delete' and removed:
            return {'ok':True,'cleanupFailed':remove_saved(st.root,*removed)}
        return {'ok':True}
    raise DeskError('未知的请求。')

def ensure_no_drafts(request):
    if request.get('drafts') is not False:
        raise DeskError('有未发送的群聊、研讨或侧边草稿。请先处理草稿再更新。')


def prepare_update(st, request, expected=None):
    try:
        version=releases.latest(releases.DIST, releases.VERSION)
    except releases.ReleaseError as exc:
        raise DeskError(str(exc)) from exc
    except PermissionError as exc:
        raise DeskError('无法读取更新目录。请检查应用目录的访问权限。') from exc
    except (OSError,ValueError,subprocess.SubprocessError) as exc:
        raise DeskError('新版应用未通过完整性检查，已保留当前窗口。') from exc
    if not version:
        return None
    if expected and version != expected:
        raise DeskError('本机版本已变化，请重新检查更新。')
    ensure_no_drafts(request)
    st.focus(request.get('room'),restarting=True)
    return version

def run(st,offline=False):
    parent=os.getppid()
    runner=Runner(st,read_quota=(lambda who:[]) if offline else None)
    try:
        st.seminar.models=catalog()
        update=serve(st,runner,st.seminar.models,offline)
    finally:
        runner.close()
    if update:
        releases.relaunch(parent,update)

def serve(st,runner,models,offline=False):
    updates=None if os.name=='nt' else updater.Updater(offline)
    update=None
    while True:
        raw=sys.stdin.buffer.readline(524289)
        if not raw:
            return update
        try:
            if len(raw)>524288:
                while raw and not raw.endswith(b'\n'):
                    raw=sys.stdin.buffer.readline(524289)
                raise DeskError('请求过长。')
            request=json.loads(raw)
            if update:
                raise DeskError('正在切换到新版本。')
            action=request.get('action') if isinstance(request,dict) else None
            if updates is None and action in ('update_check','update_status','update_install','update'):
                raise DeskError('Windows 版请从发布页下载新版压缩包。')
            if action=='update_check':
                ensure_no_drafts(request)
                result=updates.start()
            elif action=='update_status':
                result=updates.status()
            elif action=='update_install':
                ensure_no_drafts(request)
                st.focus('',restarting=True)
                result=updates.start(request.get('ticket') or '')
            elif action=='update':
                expected=updates.confirmed(request.get('ticket'))
                update=prepare_update(st,request,expected)
                result={'updating':bool(update),'version':update or releases.VERSION}
            else:
                result=dispatch(st,request,runner,models)
                if offline and action=='sync' and os.name!='nt':
                    result['seminarOnly']=False  # Exercise the preserved chat interface in native regression tests.
        except (DeskError,releases.ReleaseError) as e:
            result={'error':str(e)}
        except (ValueError,TypeError,UnicodeError,OverflowError,RecursionError):
            result={'error':'请检查输入内容。'}
        except Exception:
            result={'error':'本机数据暂时不可用，请检查磁盘可用空间和目录权限。'}
        sys.stdout.buffer.write((json.dumps(result,ensure_ascii=False,separators=(',',':'))+'\n').encode('utf-8'))
        sys.stdout.buffer.flush()
