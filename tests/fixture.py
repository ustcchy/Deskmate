"""Simulated client in a temporary discussion store only. Never invoke a model."""
import json
import sys
from pathlib import Path
import time
sys.dont_write_bytecode=True
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from store import Store,DeskError
from turns import Runner
from desktop import serve
from agents import catalog,Stream,split_answer

reset=int(time.time()+3600)*1000
reads={'codex':0,'gemini':0}

def fake_quota(who):
    reads[who]+=1
    time.sleep(.05)
    weekly=dict(minutes=10080,remaining=78 if who=='codex' else 91.26,reset=reset+86400000)
    return [weekly] if who=='codex' else [dict(minutes=300,remaining=99-.15*reads[who],reset=reset),weekly]

def fake(job,report,stop):
    stream=Stream(job,report)
    def emit(**kw):
        stream.line(json.dumps(kw))
    if job['role']=='codex':
        emit(type='thread.started')
        emit(type='turn.started')
    else:
        emit(event='init',init={})
        emit(event='step_update',step_update=dict(step_index=0,step_type='user_input',state='DONE'))
    if stop.wait(.25):raise DeskError('已停止。')
    if job['question']:
        summary,text='这是侧边摘要。','侧边测试回复。只有你与这位助手可以接续这段对话。'
    elif job['role']=='codex':
        summary='先限定评估的对象和时间范围，再比较不同方案。'
        text='建议先明确**主要指标**，再固定测试样本。这样就能比较不同方案在同一批输入上的差异。'
    else:
        summary='检视平均值能否反映所有样本的表现。'
        text='我会补充各组的结果和置信区间，检查少数样本是否影响整体判断。'
    answer='摘要：'+summary+'\n'+text
    if job.get('peer'):
        last=job['context']['public'][-1]['body']
        if last=='X 落在中心，轮到 Codex。':
            answer='[[REPLY]]\nO 落在左上角。@gemini 轮到你了。'
        elif last.startswith('O 落在左上角。'):
            answer='[[REPLY]]\n棋局暂停，等待用户决定。'
        else:
            answer='[[PASS]]'
    elif '演示井字棋' in job['context']['public'][-1]['body']:
        answer='摘要：先手。\nX 落在中心，轮到 Codex。'
    if job['role']=='codex':
        emit(type='item.completed',item=dict(type='agent_message',phase='commentary',text='我先检查评估用的样本和指标是否一致。'))
    else:
        emit(event='step_update',step_update=dict(step_index=1,step_type='agent_response',state='ACTIVE',
             text_delta=answer,usage=dict(input_tokens=1000,output_tokens=30,thinking_tokens=10)))
    stop.wait(.45 if job['role']=='codex' else .58)
    if job['role']=='codex':
        emit(type='item.completed',item=dict(type='agent_message',text=answer))
        emit(type='turn.completed',usage=dict(input_tokens=2000,output_tokens=300,cached_input_tokens=1100,reasoning_output_tokens=125))
    else:
        emit(event='step_update',step_update=dict(step_index=1,step_type='agent_response',state='DONE'))
        emit(event='result',result=dict(status='SUCCESS',response=answer,
             usage=dict(input_tokens=1000,output_tokens=150,cache_read_tokens=800,thinking_tokens=50,total_tokens=1150)))
    return split_answer(stream.output)

if __name__=='__main__':
    root=Path(sys.argv[1])
    assert root.name.startswith('web-')
    store=Store(root)
    runner=Runner(store,invoke=fake,read_quota=fake_quota)
    try:
        serve(store,runner,catalog())
    finally:
        runner.close()
