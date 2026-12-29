#!/usr/bin/python3
"""Install just this user's two local stdio entries, with backups and conservative rollback."""
import argparse
import datetime
import fcntl
import filecmp
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
import tempfile

os.umask(0o077)
sys.dont_write_bytecode=True
sys.path.insert(0,str(Path(__file__).resolve().parent))
from releases import VERSION, bundle, release_dir

HOME=Path.home()
BASE=HOME/'Library/Application Support/Tongzhuo'
BUNDLE=BASE/'同桌.app'
SCRIPT=BUNDLE/'Contents/Resources/app/desk.py'
SOURCE=bundle(release_dir(HOME),VERSION)
INSTALLED=BASE/'installed.json'
PENDING=BASE/'pending.json'
CONFIGS={'codex':HOME/'.codex/config.toml','antigravity':HOME/'.gemini/config/mcp_config.json'}
ALIAS=HOME/'.gemini/antigravity/mcp_config.json'
EXECUTABLE='/usr/bin/python3'
NAME='tongzhuo'
BEGIN='# >>> tongzhuo local chat · managed >>>'
END='# <<< tongzhuo local chat · managed <<<'

class Stop(Exception):
    pass

def args(role):
    return ['-I',str(SCRIPT),'mcp',role,'--registered']

def stanza():
    return ('\n\n'+BEGIN+'\n[mcp_servers.tongzhuo]\ncommand = "/usr/bin/python3"\nargs = '+
        json.dumps(args('codex'),ensure_ascii=False)+'\nstartup_timeout_sec = 12\ntool_timeout_sec = 65\n'+END+'\n').encode()
def gemini_entry():
    return {'command':EXECUTABLE,'args':args('gemini')}

def distinct(items):
    d={}
    for k,v in items:
        if k in d:
            raise Stop('配置含有重复的键。为避免覆盖，未自动合并。')
        d[k]=v
    return d

def parse_gem(raw):
    data=json.loads(raw.decode('utf-8-sig'),object_pairs_hook=distinct) if raw.strip() else {}
    if not isinstance(data,dict) or not isinstance(data.get('mcpServers',{}),dict):
        raise Stop('Antigravity 配置格式有变化，已停止。')
    return data

def encode(data):
    return (json.dumps(data,indent=2,ensure_ascii=False,allow_nan=False)+'\n').encode('utf-8')

def digest(raw):
    return hashlib.sha256(raw).hexdigest()

def private_dir(path):
    if path.is_symlink():
        raise Stop('拒绝写入符号链接目录。')
    path.mkdir(mode=0o700,parents=True,exist_ok=True)
    info=path.stat()
    if info.st_uid!=os.getuid() or info.st_mode & 0o077:
        raise Stop('应用数据目录不是当前用户的专用目录，已停止。')

def read_file(path):
    info=path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid()
            or info.st_nlink!=1 or info.st_size>8*1024*1024):
        raise Stop('检测到意外的文件类型、所有权或大小，已停止。')
    return path.read_bytes(),stat.S_IMODE(info.st_mode)

def current():
    for path in CONFIGS.values():
        if path.parent.resolve()!=path.parent or path.is_symlink():
            raise Stop('实际配置文件指向其他位置，已停止。')
    if not ALIAS.is_symlink() or ALIAS.resolve()!=CONFIGS['antigravity']:
        raise Stop('Antigravity 的配置链接已变动，为防止写错位置，未继续。')
    return {name:read_file(path) for name,path in CONFIGS.items()}

def synced_write(path,data,mode=0o600):
    with path.open('xb') as f:
        f.write(data)
        f.flush()
        os.fchmod(f.fileno(),mode)
        os.fsync(f.fileno())

def replace_file(path,expected,replacement):
    tmp=path.parent/('.tongzhuo-'+secrets.token_hex(12)+'.tmp')
    try:
        synced_write(tmp,*replacement)
        if read_file(path)!=expected:
            raise Stop('客户端刚刚更新了配置。已保留最新内容。')
        os.replace(tmp,path)
    finally:
        tmp.unlink(missing_ok=True)

def change_pair(before,after):
    touched=[]
    try:
        for k,p in CONFIGS.items():
            if before[k]!=after[k]:
                replace_file(p,before[k],after[k])
                touched.append(k)
        if current()!=after:
            raise Stop('客户端并发修改了配置，未能确认写入。')
    except BaseException as original:
        trouble=[]
        for k in reversed(touched):
            try:
                replace_file(CONFIGS[k],after[k],before[k])
            except (OSError,Stop):
                trouble.append(k)
        if trouble:
            raise Stop('检测到配置并发更改，保留了备份。未回写 ' + ', '.join(trouble)) from original
        raise

def desired(before):
    codex=before['codex'][0]
    text=codex.decode('utf-8')
    if BEGIN in text or END in text or re.search(r'(?i)\bmcp_servers\b.{0,16}\btongzhuo\b',text):
        raise Stop('已有同名 Codex 配置，未覆盖。')
    cfg=parse_gem(before['antigravity'][0])
    servers=cfg.setdefault('mcpServers',{})
    if NAME in servers:
        raise Stop('已有同名 Antigravity 配置，未覆盖。')
    servers[NAME]=gemini_entry()
    return {'codex':(codex+stanza(),0o600),'antigravity':(encode(cfg),0o600)}

def verify_bundle(path):
    if not path.is_dir() or path.is_symlink():
        raise Stop('找不到完整的 Trio 应用，请先构建当前版本的 Trio。')
    if any(p.is_symlink() for p in path.rglob('*')):
        raise Stop('Trio 应用含意外的文件链接，已停止。')
    for name in ['desk.py','store.py','bridge.py','desktop.py','turns.py','agents.py','clients.py',
                 'recall.py','codex_history.py','gemini_recall.py','research.py','seminar.py','seminar_protocol.py','seminar_history.py','quota.py','releases.py','setup_local.py','updater.py','official.py','build.zsh','bundle.txt',
                 'web/index.html','web/app.js','web/seminar.js','web/seminar.css','web/workshop.js','web/workshop.css','web/style.css','web/brand.svg']:
        if not (path/'Contents/Resources/app'/name).is_file():
            raise Stop('Trio 应用资源不完整，未接入。')
    if subprocess.run(['/usr/bin/codesign','--verify','--strict',str(path)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode:
        raise Stop('Trio 应用本机签名校验失败，未接入。')

def prepare_bundle():
    if BUNDLE.exists():
        verify_bundle(BUNDLE)
        if SOURCE.is_dir() and SOURCE.resolve()!=BUNDLE.resolve():
            verify_bundle(SOURCE)
            for file in SOURCE.rglob('*'):
                if file.is_file():
                    installed=BUNDLE/file.relative_to(SOURCE)
                    if not installed.is_file() or not filecmp.cmp(file,installed,shallow=False):
                        raise Stop('本机已有不同版本的 Trio，未覆盖。')
        return
    verify_bundle(SOURCE)
    with tempfile.TemporaryDirectory(dir=str(BASE),prefix='build-') as tmp:
        target=Path(tmp)/'同桌.app'
        # Let APFS share the unchanged bundled CLI with the source build.
        subprocess.run(['/bin/cp','-cR',SOURCE,target],check=True)
        verify_bundle(target)
        if BUNDLE.exists():
            raise Stop('应用目录已变动，未覆盖。')
        target.rename(BUNDLE)

def backup(before,after,reason):
    parent=BASE/'backups'
    private_dir(parent)
    label=datetime.datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+reason+'-'+secrets.token_hex(4)
    folder=parent/label
    private_dir(folder)
    info={'folder':label,'format':1,'files':{}}
    for k,p in CONFIGS.items():
        raw,mode=before[k]
        synced_write(folder/(k+'.before'),raw)
        if read_file(folder/(k+'.before'))!=(raw,0o600):
            raise Stop('备份验证失败，没有修改客户端配置。')
        info['files'][k]={'path':str(p),'before':digest(raw),'mode':mode,'after':digest(after[k][0])}
    synced_write(folder/'record.json',encode(info))
    return info

def load_record(path):
    info=json.loads(read_file(path)[0])
    label=info['folder']
    if not re.fullmatch(r'\d{8}-\d{6}-install-[a-f0-9]{8}',label):
        raise Stop('备份记录不匹配。')
    folder=BASE/'backups'/label
    if folder.resolve()!=folder or read_file(folder/'record.json')[0]!=encode(info):
        raise Stop('备份元数据不匹配，未修改设置。')
    before={}
    for k,p in CONFIGS.items():
        f=info['files'][k]
        raw=read_file(folder/(k+'.before'))[0]
        if f['path']!=str(p) or digest(raw)!=f['before']:
            raise Stop('备份内容校验失败，未修改设置。')
        before[k]=(raw,f['mode'])
    after=desired(before)
    if any(digest(v[0])!=info['files'][k]['after'] for k,v in after.items()):
        raise Stop('安装版本不匹配，未修改设置。')
    return before,after,folder

def plan_remove(live,original,applied):
    planned={}
    for k,(data,mode) in live.items():
        if data==applied[k][0] or data==original[k][0]:
            planned[k]=original[k]
            continue
        if k=='codex':
            chunk=stanza()
            if data.count(chunk)==1:
                prefix,tail=data.split(chunk)
                rest=[line.strip() for line in tail.splitlines() if line.strip() and not line.lstrip().startswith(b'#')]
                if rest and not rest[0].startswith(b'['):
                    raise Stop('Trio 的 Codex 配置块后出现新字段，保留现状。')
                data=prefix+(b'\n' if tail and not prefix.endswith(b'\n') and not tail.startswith(b'\n') else b'')+tail
            elif b'tongzhuo' in data.lower():
                raise Stop('Trio 的 Codex 配置已被单独编辑，未自动覆盖。')
        else:
            cfg=parse_gem(data)
            servers=cfg.get('mcpServers',{})
            if NAME in servers:
                if servers[NAME]!=gemini_entry():
                    raise Stop('Trio 的 Antigravity 配置已被单独编辑，未自动覆盖。')
                del servers[NAME]
                if not servers and 'mcpServers' not in parse_gem(original[k][0]):
                    cfg.pop('mcpServers',None)
                if cfg==parse_gem(original[k][0]):
                    planned[k]=original[k]
                    continue
                data=encode(cfg)
        planned[k]=(data,mode)
    return planned

def describe(live):
    x=live['codex'][0].count(stanza())==1
    y=parse_gem(live['antigravity'][0]).get('mcpServers',{}).get(NAME)==gemini_entry()
    print('Codex 配置', '匹配' if x else '未接入或有改动')
    print('Antigravity 配置', '匹配' if y else '未接入或有改动')
    print('Antigravity 原链接', '正常' if ALIAS.is_symlink() else '异常')
    if INSTALLED.is_file():
        original,applied,folder=load_record(INSTALLED)
        print('备份校验通过',folder.name)
        if x and y:
            print('回退方式', '原样还原' if live==applied else '按当前配置移除 Trio 项')
        return x and y
    print('尚未接入' if not PENDING.exists() else '存在未完成的安装记录，可运行回退')
    return False

def main():
    p=argparse.ArgumentParser()
    p.add_argument('action',choices=['install','plan','status','remove','preview-remove'])
    op=p.parse_args().action
    if op=='plan':
        live=current()
        if INSTALLED.is_file():
            return 0 if describe(live) else 1
        proposed=desired(live)
        if plan_remove(proposed,live,proposed)!=live:
            raise Stop('预计无法完整还原，未接入。')
        print('配置预检通过。只新增两个 tongzhuo 本地条目，保留原符号链接。')
        return 0
    if op=='status':
        return 0 if describe(current()) else 1
    private_dir(BASE)
    with (BASE/'setup.lock').open('a') as fp:
        fcntl.flock(fp,fcntl.LOCK_EX)
        live=current()
        if op=='install':
            if INSTALLED.is_file():
                print('存在安装记录，没有重复写入。')
                return 0 if describe(live) else 1
            if PENDING.exists():
                raise Stop('上一次安装未完成，请先使用回退接入。')
            result=desired(live)
            if plan_remove(result,live,result)!=live:
                raise Stop('回退预检失败，未修改客户端配置。')
            prepare_bundle()
            info=backup(live,result,'install')
            synced_write(PENDING,encode(info))
            load_record(PENDING)
            change_pair(live,result)
            try:
                PENDING.replace(INSTALLED)
            except OSError:
                change_pair(result,live)
                raise
            print('两个本地工具已接入，没有重启客户端或调用模型。')
            return 0 if describe(current()) else 1
        record=INSTALLED if INSTALLED.exists() else PENDING
        if not record.exists():
            print('没有活动的接入记录，无需回退。')
            return 0
        original,applied,folder=load_record(record)
        result=plan_remove(live,original,applied)
        for k in CONFIGS:
            print(k,'将按备份原样恢复' if result[k]==original[k] else '保留后来的变更，只移除 Trio 项')
        if op=='preview-remove':
            return 0
        backup(live,result,'rollback')
        change_pair(live,result)
        try:
            record.replace(folder/('disabled-'+secrets.token_hex(6)+'.json'))
        except OSError:
            change_pair(result,live)
            raise
        print('已回退两个客户端的接入。应用、讨论和备份都保留在本机。')
        return 0

if __name__=='__main__':
    try:
        sys.exit(main())
    except Stop as e:
        print('Trio：'+str(e),file=sys.stderr)
        sys.exit(2)
    except (ValueError,TypeError,UnicodeError,KeyError):
        print('Trio：配置或备份无法安全解析，请保留现有文件。',file=sys.stderr)
        sys.exit(2)
    except OSError as e:
        print('Trio：本机文件操作未完成，错误号 '+str(e.errno)+'。未关闭任何客户端。',file=sys.stderr)
        sys.exit(2)
