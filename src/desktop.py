"""Private line-oriented IPC for the Mac window."""
import json
import os
import subprocess
import sys
import releases
from store import DeskError, clean, MAX_BODY
from agents import catalog, validate, system_proxy
from turns import Runner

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
        raise DeskError('请先打开同桌。')
    st.focus(room)
    subprocess.run(['/usr/bin/open',str(bundle)],stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=8,
                   close_fds=True,check=True,
                   env={'HOME':os.path.expanduser('~'),'PATH':'/usr/bin:/bin','LANG':'en_US.UTF-8'})

def dispatch(st,p,runner=None,models=None):
    if not isinstance(p,dict):
        raise DeskError('请求格式有误。')
    act=p.get('action')
    room=p.get('room','')
    if not isinstance(room,str):
        raise DeskError('请选择一个讨论。')
    def notify(cancel_room=None,tid=None):
        if runner:
            runner.notify(cancel_room,tid)
    if act=='sync':
        selected=st.take_focus() if p.get('take_focus') is True else ''
        out=st.snapshot(selected or room,0 if selected else p.get('known'))
        out['installed']=(st.root/'installed.json').is_file()
        out['appVersion']=releases.VERSION
        out['seen']=tools_seen(st.root) if out['installed'] else {}
        out['focus']=selected
        out['catalog']=models or catalog()
        if p.get('network') is True:
            out['proxy']=system_proxy().get('HTTPS_PROXY','')
        if runner and runner.quotas:
            out['quotas']=runner.quotas.snapshot(refresh=p.get('stats') is True,
                                                force=p.get('refresh') is True)
        return out
    if act=='preferences':
        st.set_preferences(p,validate(p.get('profiles'),models or catalog()))
        notify()
        return {'ok':True}
    if act=='theme':
        st.set_theme(p.get('value'))
        return {'ok':True}
    if act=='create':
        profiles=validate(p.get('profiles'),models or catalog())
        body=clean(p['body'],MAX_BODY) if p.get('body') else None
        rid,_=st.create(p.get('title'),body=body,profiles=profiles,policy=p.get('policy'),
                        default_recipient=p.get('default_recipient'),peer_mode=p.get('peer_mode'))
        if body:
            notify()
        return {'room':rid}
    if act=='configure':
        st.configure(room,validate(p.get('profiles'),models or catalog()))
        return {'ok':True}
    if act=='recipient':
        st.set_recipient(p.get('value'))
        return {'ok':True}
    if act=='send':
        body=clean(p.get('body'),MAX_BODY)
        item=st.send(room,'me',body,None,p.get('nonce'),trigger=True)
        notify()
        return {'id':item['id']}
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
        notify(room if act=='cancel' else None,p['id'])
        return {'ok':True}
    if act=='defaults':
        st.restore_defaults()
        return {'ok':True}
    if act in ('rename','pause','allow','policy','pin','approve','block','delete','archive','permissions','peer_mode'):
        st.control(room,act,p.get('value'),p.get('id'))
        if act=='delete' or (act=='pause' and p.get('value')):
            notify(room)
        elif act in ('approve','block','archive','peer_mode'):
            notify()
        if runner and runner.clients and (act=='delete' or (act in ('pause','archive') and p.get('value'))):
            runner.clients.drop(room)
        return {'ok':True}
    raise DeskError('未知的请求。')

def prepare_update(st, request):
    try:
        version=releases.latest(releases.DIST, releases.VERSION)
    except releases.ReleaseError as exc:
        raise DeskError(str(exc)) from exc
    except PermissionError as exc:
        raise DeskError('无法读取更新目录。请检查同桌对应用所在文件夹的访问权限。') from exc
    except (OSError,ValueError,subprocess.SubprocessError) as exc:
        raise DeskError('新版应用未通过完整性检查，已保留当前窗口。') from exc
    if not version:
        return None
    if request.get('drafts') is not False:
        raise DeskError('有未发送的群聊或侧边草稿。请先处理草稿再更新。')
    st.focus(request.get('room'),restarting=True)
    return version

def run(st,offline=False):
    parent=os.getppid()
    runner=Runner(st,read_quota=(lambda who:[]) if offline else None)
    try:
        update=serve(st,runner,catalog())
    finally:
        runner.close()
    if update:
        releases.relaunch(parent,update)

def serve(st,runner,models):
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
            if isinstance(request,dict) and request.get('action')=='update':
                update=prepare_update(st,request)
                result={'updating':bool(update),'version':update or releases.VERSION}
            else:
                result=dispatch(st,request,runner,models)
        except DeskError as e:
            result={'error':str(e)}
        except (ValueError,TypeError,UnicodeError,OverflowError,RecursionError):
            result={'error':'请检查输入内容。'}
        except Exception:
            result={'error':'本机数据暂时不可用，请检查磁盘可用空间和目录权限。'}
        sys.stdout.buffer.write((json.dumps(result,ensure_ascii=False,separators=(',',':'))+'\n').encode('utf-8'))
        sys.stdout.buffer.flush()
