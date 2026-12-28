"""Explicitly opt in to a short, billable end-to-end check, never part of discovery."""
import shutil
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

sys.dont_write_bytecode=True
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from clients import codex_env
from desktop import dispatch
from store import DEFAULT_DIR, Store
from turns import Runner
from agents import catalog
from seminar_protocol import default_config


def main(gemini=False,experiment=False):
    if shutil.disk_usage(Path.cwd()).free < 3*1024**3:
        sys.exit('Insufficient free space for a live check.')
    with tempfile.TemporaryDirectory(prefix='deskmate-live-') as tmp, patch(
            'clients.codex_env',lambda root:codex_env(DEFAULT_DIR)):
        st=Store(Path(tmp))
        models=catalog()
        conf=default_config(models)
        for role,member in conf['people'].items():
            if gemini and role=='b':
                member.update(provider='gemini',model=models['gemini'][0]['model'])
            else:
                member.update(provider='codex',model='gpt-6.2-sol')
            member.update(effort='low',search=False,memory=False,commands=False)
        if experiment:
            conf['experiments']=True
            conf['people']['a']['commands']=True
        runner=Runner(st,read_quota=lambda who:[])
        def request(op,room='',**kw):
            return dispatch(st,dict(action='seminar',op=op,room=room,**kw),runner,models)
        try:
            request('defaults',config=conf)
            rid=request('create')['room']
            req=('测试议题。仅根据以下虚构数据，判断午餐应选哪个窗口。甲最近三次等待 4、5、6 分钟，乙 2、4、12 分钟。'
                 '重点比较平均时间和波动。只讨论这一个议题，A 和 B 分别调研一条简短初稿，每人不超过 100 字。'
                 '两份交齐后，请安排 A 再 B 各一次交叉核验，然后直接结束并写简短报告。'
                 '沿用所有默认成员和权限，不用任何工具、实验、记忆或搜索，不需要时间或额度目标。请直接提出计划。')
            if experiment:
                req=('用虚构数据核对数字之和。数值 216、327、515。只讨论这一个议题，每人每次发言不超过 80 字。'
                     'A 和 B 先各独立心算提交初稿，初稿中不要用工具。两份交齐后，主持人请用 experiment 单独派给 A 执行一次本机 CPU 实验，'
                     '只运行 /usr/bin/python3 -IB -c "print(sum([216,327,515]))"。然后由 B 心算核验，直接给我简短报告。'
                     '只允许上述一条命令。不读写文件，不联网、不开记忆、禁用 GPU。不需要时间或额度目标。'
                     '沿用默认方案中已有的权限，直接给计划，写全原始数字、实验命令、限制和步骤。')
            request('send',rid,body=req)
            end=time.monotonic()+300
            seen=0
            statuses=set()
            while time.monotonic()<end:
                view=st.snapshot(rid)
                s=view['seminar']
                for msg in view['messages'][seen:]:
                    print(msg['seq'],msg['sender'],msg['body'][:150].replace('\n',' '),flush=True)
                seen=len(view['messages'])
                for t in view['turns']:
                    if t['state']=='failed':
                        raise RuntimeError((t['role'],t['error']))
                    for mention in t.get('mentions',[]):
                        key=(t['role'],mention['delivery'])
                        if key not in statuses:
                            print('mention',key,flush=True)
                            statuses.add(key)
                if s['state']=='ready':
                    assert not s['proposed'].get('gpu') and s['proposed']['experiments']==experiment
                    assert len(s['plan']['agenda'])==1
                    for role,member in s['proposed']['people'].items():
                        assert not any(member[k] for k in ('search','memory'))
                        assert member['commands']==(experiment and role=='a')
                        assert member['model']==conf['people'][role]['model']
                    materials=s['plan']['materials']
                    assert all(str(x) in materials for x in ((216,327,515) if experiment else (4,5,6,12))),materials
                    request('start',rid,revision=s['revision'])
                elif s['state']=='finished' and s['recorded']==view['rooms'][0]['seq']:
                    assert s['report'] and s['minutes']
                    with st.db() as db:
                        count=dict(db.execute("""SELECT role,count(DISTINCT native) FROM session_history h
                                  JOIN attempts a ON h.attempt=a.id JOIN turns t ON t.id=a.turn GROUP BY role"""))
                        print('sessions',count,flush=True)
                        assert count==dict(a=1,b=1,chair=1,scribe=1)
                    print('completed',len(view['turns']),'calls,',s['recorded'],'public posts,',
                          len(s['minutes']),'minutes,',len(s['report']),'report chars',flush=True)
                    if experiment:
                        tasks={t['turn']:t['kind'] for t in s['tasks']}
                        runs=[(t['role'],tasks[t['id']],e['label']) for t in view['turns'] for a in t['attempts']
                              for e in a['metrics'].get('events',[]) if e['kind']=='commandDone']
                        print('command completion events',runs,flush=True)
                        assert runs==[('a','experiment','命令已完成')]
                        assert any(tasks[t['id']]=='verify' and t['role']=='b' for t in view['turns'])
                        assert '1058' in s['report'].replace(',','')
                    else:
                        assert sum(t['kind']=='speak' for t in s['tasks'])>=2
                    return
                if len(view['turns'])>26 or not any(t['state'] in ('running','queued') for t in view['turns']) and s['state']!='ready':
                    raise RuntimeError(('no further progress or too many turns',s['state'],s['schedule']))
                time.sleep(.3)
            raise RuntimeError('test timeout')
        finally:
            runner.close()


if __name__=='__main__':
    if sys.argv[1:] not in (['--live'],['--live','--gemini'],['--live','--experiment']):
        sys.exit('Opt in with --live, optionally --gemini for B or --experiment for one CPU calculation. Uses quota.')
    main('--gemini' in sys.argv,'--experiment' in sys.argv)
