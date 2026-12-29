"""Simulated client in a temporary discussion store only. Never invoke a model."""
import json
import sys
from pathlib import Path
import time
import uuid
sys.dont_write_bytecode=True
sys.path.insert(0,sys.argv[2] if len(sys.argv)>2 else str(Path(__file__).resolve().parents[1]/'src'))
from store import Store,DeskError
from turns import Runner
from desktop import serve
import codex_history
import seminar_history
from agents import catalog,Stream,split_answer

MARKDOWN=r"""## 两组实验的差异

按**「相同样本」**比较两种设置，重点看**平均误差**和波动。每组的样本数为 $n=128$，误差记作 \(e_i\)。

| 实验组 | 平均误差 | 变化 | 说明 |
| :--- | ---: | ---: | :--- |
| 基线 | 0.084 | — | 默认配置 |
| 调整后 | **0.061** | −27.4% | 固定种子 |

### 计算方式

\[
\operatorname{RMSE}=\sqrt{\frac{1}{n}\sum_{i=1}^{n} e_i^2}
\]

1. 固定数据划分，保留 `seed`。
2. 分别记录两种结果。
   - 计算置信区间。
   - 比较最差的一组。

> 这只是演示数据。详见[实验说明](https://example.org/notes)。

```python
value = "**literal** $x$ <b>"
```

$$\begin{pmatrix}a&b\\c&d\end{pmatrix}$$"""

reset=int(time.time()+3600)*1000
reads={'codex':0,'gemini':0}

def fake_quota(who):
    reads[who]+=1
    time.sleep(.05)
    weekly=dict(minutes=10080,remaining=78 if who=='codex' else 91.26,reset=reset+86400000)
    return [weekly] if who=='codex' else [dict(minutes=300,remaining=99-.15*reads[who],reset=reset),weekly]

def meeting(job,report,stop):
    role,task,data=job['role'],job['kind'],job['context']
    start=job['started']
    events=[dict(at=start,kind='ready',label='客户端已就绪')]
    if task=='side':
        events.append(dict(at=start,kind='note',label='进度更新',text='私聊专属进度'))
    elif role=='a' and task=='draft':
        events.extend([dict(at=start+20,kind='summary',label='思考摘要',text='已核对两组样本的配对关系。'),
                       dict(at=start+40,kind='web',label='搜索公开网页')])
    elif role=='a':
        store.record_session(job,str(uuid.uuid4()),{})
        events.append(dict(at=start+30,kind='note',label='进度更新'))
    report('正在整理材料',metrics={'events':events,'usage':dict(total=800,input=652,output=148,cached=120)})
    if stop.wait(.75 if role=='b' else .18):
        raise DeskError('已停止。')
    if task=='side':
        return '','这是仅在侧边可见的核验建议。'
    if role=='scribe':
        msg=data['public'][0]
        note=dict(a='议题 1：建议按配对样本计算差异及置信区间。',b='要求区分样本变动和重复运行的波动。',chair='主持人明确了评测目标与下一步安排。',system='按安排继续独立复核。',me='用户补充了核验要求。')[msg['sender']]
        return '',json.dumps(dict(seq=msg['seq'],note=note))
    if role=='chair':
        if not data.get('state')=='live':
            decision=dict(action='plan',message='先讨论如何选对照，再核验误差是否稳定。两位会独立调研，最后交叉核对。请确认以下安排。',
                plan=dict(goal='找出能公平比较两种方法的实验方案',materials='同一批样本，每种设置各运行三次。',
                          agenda=['如何选择配对的对照组？','如何衡量重复运行的波动？'],index=1,
                          assignments=dict(a='设计配对样本实验',b='独立检查对照与混杂因素'),max_minutes=90))
            if any('分阶段核验' in m['body'] for m in data['public']):
                decision['plan']['agenda']=['独立调研与初稿','第一轮交叉核验','第二轮核对波动','第三轮检查局限','主持人总结报告']
        elif data['schedule'].get('pending'):
            decision=dict(action='wait',message='')
        elif data.get('next_stage',{}).get('action')=='discuss':
            index=data['next_stage']['index']
            tasks={2:'请先核对配对样本的选择。',3:'请检查重复测量的波动。',4:'核对样本量和结论的适用范围。'}
            decision=dict(action='discuss',title='配对样本与重复测量',message=tasks[index],order=['a','b'])
        elif any('阶段汇报' in m['body'] for m in data['public']):
            decision=dict(action='finish',message='两位已完成交叉核验。建议使用配对对照，单独报告重复测量误差。',
                          report='## 结论与依据\n采用配对样本 [#2] 和三次独立重复 [#3]。\n\n## 局限与分歧\n重复次数仍需试验确定。\n\n## 后续建议\n先做小规模验证。')
        else:
            decision=dict(action='discuss',title='配对样本与重复测量',message='请围绕配对样本与重复测量，依次核查另一份初稿。',order=['a','b'])
        if data.get('next_stage',{}).get('action')==decision['action']:
            decision['plan']=dict(index=data['next_stage']['index'])
        return '',json.dumps(decision,ensure_ascii=False)
    if task=='draft':
        if role=='a':return '','建议固定输入样本，在同一组样本上计算差值。**主要指标**用配对误差，同时保留置信区间。'
        return '','建议区分样本波动和运行波动。每种条件至少重复三次，并保留每次原始结果。'
    if data['topic']=='第二轮核对波动':
        return '','阶段汇报：同时报告样本间差异和样本内波动。' if data['last'] else '建议把每个样本三次测量的标准差单独列出。'
    if data['topic']=='第三轮检查局限':
        return '','阶段汇报：先做小规模验证，再决定样本量。' if data['last'] else '增加重复次数不能替代增加独立样本。'
    return '','阶段汇报：主要结论一致，重复次数仍待核对。' if data.get('last') else '已交叉核验。还需要控制输入顺序和随机种子。'


def fake(job,report,stop):
    if job.get('seminar'):
        return meeting(job,report,stop)
    stream=Stream(job,report)
    def emit(**kw):
        stream.line(json.dumps(kw))
    if stream.role=='codex':
        emit(type='thread.started')
        emit(type='turn.started')
    else:
        emit(event='init',init={})
        emit(event='step_update',step_update=dict(step_index=0,step_type='user_input',state='DONE'))
    if stop.wait(.25):raise DeskError('已停止。')
    if job['question']:
        summary,text='这是侧边摘要。','侧边测试回复。只有你与这位助手可以接续这段对话。'
    elif stream.role=='codex':
        summary='先限定评估的对象和时间范围，再比较不同方案。'
        text='建议先明确**主要指标**，再固定测试样本。这样就能比较不同方案在同一批输入上的差异。'
    else:
        summary='检视平均值能否反映所有样本的表现。'
        text='我会补充各组的结果和置信区间，检查少数样本是否影响整体判断。'
    answer='摘要：'+summary+'\n'+text
    if job['context'].get('mentions'):
        answer='摘要：已合并预算限制。\n预算控制在一万元以内。'
    elif job.get('peer'):
        last=job['context']['public'][-1]['body']
        if last=='X 落在中心，轮到 Codex。':
            answer='[[REPLY]]\nO 落在左上角。@gemini 轮到你了。'
        elif last.startswith('O 落在左上角。'):
            answer='[[REPLY]]\n棋局暂停，等待用户决定。'
        else:
            answer='[[PASS]]'
    elif '演示井字棋' in job['context']['public'][-1]['body']:
        answer='摘要：先手。\nX 落在中心，轮到 Codex。'
    elif '演示中途插话' in job['context']['public'][-1]['body']:
        stop.changed.wait(4)
        answer='本轮完整方案'
    if job.get('study'):
        phase=job['study']['phase']
        answer={'plan':'问题 1：如何设置对照？\n问题 2：怎样报告误差？\n问题 3：如何验证重复性？',
            'explore':'建议先固定样本，再随机安排运行顺序。用[实验记录](https://example.org/evaluation)对齐每次运行的输入。\n\n小结：先保证对照可比。\n未决：需要多少次重复？',
            'check':'需区分样本方差与运行方差。参考[同一记录](https://example.org/evaluation)，用独立重复估计后者。\n\n小结：分别报告两类误差。',
            'report':'## 结论与建议\n\n建议用配对样本、随机顺序和独立重复进行评测。\n\n## 仍有分歧\n\n重复次数取决于实际方差。'}.get(phase,'小结：先做预实验，再决定正式样本量。')
        if phase=='report':
            seq=job['study']['record'][0]['seq']
            answer+=f' 见先前的调研 [#{seq}]。\n\n未决：如何确定最小重复次数？'
            if job['study']['topic']=='研讨补充测试':
                answer+=f'\n\n无效 [#999999] 或行内代码 `[#{seq}]`'
        if job['study']['topic']=='研讨补充测试' and not job['study']['supplements']:
            answer='资料不足。\n**需要用户补充：** 请指定对照版本。'
    if job['pure_mode']:
        answer=split_answer(answer)[1].removeprefix('[[REPLY]]\n')
        if not job['peer'] and not job['question'] and '演示纯净长回复' in job['context']['public'][-1]['body']:
            answer='摘要：这是正文第一行。\n'+('分段测试内容。'*2500)+'\n原文结尾'
    if job['context']['public'][-1]['body']=='@codex 演示 Markdown':
        answer=MARKDOWN
    if stream.role=='codex':
        emit(type='item.completed',item=dict(type='agent_message',phase='commentary',text='我先检查评估用的样本和指标是否一致。'))
    else:
        emit(event='step_update',step_update=dict(step_index=1,step_type='agent_response',state='ACTIVE',
             text_delta=answer,usage=dict(input_tokens=1000,output_tokens=30,thinking_tokens=10)))
    stop.wait(.45 if job['role']=='codex' else .58)
    if stream.role=='codex':
        emit(type='item.completed',item=dict(type='agent_message',text=answer))
        emit(type='turn.completed',usage=dict(input_tokens=2000,output_tokens=300,cached_input_tokens=1100,reasoning_output_tokens=125))
    else:
        emit(event='step_update',step_update=dict(step_index=1,step_type='agent_response',state='DONE'))
        emit(event='result',result=dict(status='SUCCESS',response=answer,
             usage=dict(input_tokens=1000,output_tokens=150,cache_read_tokens=800,thinking_tokens=50,total_tokens=1150)))
    return split_answer(stream.output,job['pure_mode'])

if __name__=='__main__':
    root=Path(sys.argv[1])
    assert root.name.startswith('web-')
    codex_history.projects=lambda:[dict(id='a',name='示例项目'),dict(id='b',name='第二个项目'),
                                   dict(id='c',name='<测试 & 转义>')]
    def choices(source,unused,exclude=''):
        if source=='codex':
            return codex_history.projects()
        return [dict(id='11111111-2222-3333-4444-555555555555',
                     name='模拟历史讨论' if source=='desk' else '桌面模型讨论',detail='测试')]
    seminar_history.choices=choices
    def fake_progress(home,sid,started,ended,events,omitted=0):
        return [dict(index=i,at=e['at'],kind='note',text='本轮核对输入的先后顺序。')
                for i,e in enumerate(events) if e['kind']=='note' and 'text' not in e]
    codex_history.progress_text=fake_progress
    store=Store(root)
    runner=Runner(store,invoke=fake,read_quota=fake_quota)
    try:
        serve(store,runner,catalog())
    finally:
        runner.close()
