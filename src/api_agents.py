"""OpenAI-compatible seminar agents. The native transport owns credentials and HTTP."""
import json
import sys
from pathlib import Path
import re
import subprocess
import time
from urllib.parse import urlsplit

from store import DeskError

WINDOWS=sys.platform=='win32'
NATIVE=('codex','gemini')
API=('deepseek','custom')
NAMES=dict(codex='Codex',gemini='Gemini',deepseek='DeepSeek',custom='API')
DEEPSEEK='https://api.deepseek.com'
# Indexed by the revision saved in global preferences. Only list changed defaults.
SPECIALTY_HISTORY=(
    dict(codex='实现、实验设计与复现',gemini='资料调研、寻找反例与独立核验',
         deepseek='分析推理、检查假设与论证',custom='独立分析与核验'),
    dict(codex='严谨拆解问题，设计对照实验，编写和调试代码，复现并核验结果',
         gemini='调研文献，跨领域联想，跳出已有框架提出新假设和替代方案',
         deepseek='独立审查论证，识别隐含前提，寻找反例，指出证据缺口'),
)
DEFAULTS=dict(codex='系统调研文献与技术资料，严谨分析问题，核查证据与数据，擅长实验设计、代码实现、调试和结果复现。',
              gemini='广泛调研文献与前沿动态，擅长跨领域联想、发散思考，发现潜在联系，提出创新假设和替代方案。',
              deepseek='擅长逻辑推演、数学分析与独立审查，识别隐含假设，寻找反例，发现论证漏洞和证据缺口。',
              custom='')


def endpoint(value):
    error=DeskError('请填写 HTTPS API 基础地址，勿带密钥或参数。本机支持 HTTP。')
    if not isinstance(value,str) or len(value)>512 or not re.fullmatch(
            r'https?://(?:[A-Za-z0-9.-]+|\[::1\])(?::[0-9]{1,5})?(?:/[A-Za-z0-9._~-]+)*/?',value):
        raise error
    parsed=urlsplit(value)
    try:
        if parsed.port==0:
            raise error
    except ValueError:
        raise error
    if parsed.scheme=='http' and parsed.hostname not in ('localhost','127.0.0.1','::1'):
        raise error
    if any(x in ('.','..') for x in parsed.path.split('/')):
        raise error
    url=value.rstrip('/')
    return url[:-len('/chat/completions')] if url.endswith('/chat/completions') else url


def profiles(saved=None):
    if saved is None:
        saved={}
    if not isinstance(saved,dict) or set(saved)-set(NAMES):
        raise DeskError('请检查 Agent 配置。')
    out={}
    for key,default in DEFAULTS.items():
        item=saved.get(key,{})
        if not isinstance(item,dict) or set(item)-({'specialty','url','model','label'} if key=='custom' else {'specialty'}):
            raise DeskError('请检查 Agent 配置。')
        specialty=item.get('specialty',default)
        if not isinstance(specialty,str) or len(specialty)>240 or (key!='custom' and not specialty.strip()):
            raise DeskError('请填写 Agent 的能力，最多 240 字。')
        out[key]=dict(specialty=specialty.strip())
        if key=='custom':
            model=item.get('model','')
            label=item.get('label','API')
            if not isinstance(model,str) or not re.fullmatch(r'[A-Za-z0-9_.:/@+-]{0,160}',model):
                raise DeskError('请核对 API 模型名。')
            if (not isinstance(label,str) or not re.fullmatch(r'[A-Za-z0-9_\u4e00-\u9fff-]{1,24}',label)
                    or label.lower() in ('a','b','chair','主持人','记录员','你','系统','codex','gemini','deepseek','trio')):
                raise DeskError('自定义 Agent 请使用独立的简短名称，不含空格。')
            url=item.get('url','')
            out[key].update(label=label,url=endpoint(url) if url!='' else '',model=model)
    return out


def models_for(agents):
    def option(model):
        return dict(model=model,name=model,levels=['default'],default='default')
    custom=agents['custom']['model']
    return dict(deepseek=[option('deepseek-flash'),option('deepseek-v4-pro')],
                custom=[option(custom)] if custom and agents['custom']['url'] else [])


def request(engine,base,model,prompt=None,stop=None):
    """stdin carries the task. stdout carries only a status or a final completion."""
    if engine not in API:
        raise DeskError('未知 API。')
    payload=dict(provider=engine,base=DEEPSEEK if engine=='deepseek' else endpoint(base),model=model)
    if prompt is not None:
        payload['prompt']=prompt
    if WINDOWS:
        command=[sys.executable,'-IBS','-X','utf8',str(Path(__file__).with_name('windows_api.py'))]
    else:
        command=[str(Path(__file__).resolve().parents[2]/'MacOS'/'Tongzhuo'),'--agent-request']
    deadline=time.monotonic()+(620 if prompt is not None else 25)
    try:
        with subprocess.Popen(command,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as proc:
            data=json.dumps(payload,ensure_ascii=False).encode()
            try:
                while True:
                    if stop and stop.is_set():
                        raise DeskError('已停止。')
                    if time.monotonic()>=deadline:
                        raise DeskError('API 请求超时。')
                    try:
                        output,_=proc.communicate(data,timeout=.5)
                        break
                    except subprocess.TimeoutExpired:
                        data=None
            finally:
                if proc.poll() is None:
                    proc.kill()
            result=json.loads(output)
            if isinstance(result,dict):
                return result
    except (OSError,ValueError):
        pass
    raise DeskError('API 请求未完成，请检查应用和网络。')


def generate(store,job,report,stop):
    from agents import token_usage
    from seminar_protocol import instructions
    from store import now
    if stop.is_set():
        raise DeskError('已停止。')
    job=store.before_prompt(job)
    profile=job['profile']
    prompt=instructions(job,'当前仅能对话，无法访问本机、历史或工具。')
    start=dict(kind='start',label='请求 API 回复',at=now())
    report('正在等待 API 回复','',dict(events=[start],promptChars=len(prompt)))
    result=request(profile['provider'],job['api_base'],profile['model'],prompt,stop)
    if result.get('state')!='ready' or not result.get('text'):
        config_error=('无法读取本机密钥，请检查当前 Windows 账户与目录权限。' if WINDOWS
                      else '无法读取本机 config.json，请检查格式与文件权限。')
        reason={'key':'请在「模型与连接」中设置 API Key。','config':config_error,
                'login':'密钥未通过验证，请检查 API Key 和访问权限。',
                'balance':'API 余额不足。','busy':'API 请求过于频繁。','model':'请检查 API 地址和模型名。',
                'partial':'API 回复不完整，请缩短上下文后再试。','redirect':'已拒绝 API 重定向，请核对地址。'}
        raise DeskError(reason.get(result.get('state'),'API 请求失败，请检查地址、网络和模型。'))
    usage=result.get('usage') or {}
    end=dict(kind='answer',label='已收到 API 回复',at=now())
    report('已收到回复','',dict(events=[start,end],settled=bool(usage),usage=token_usage(dict(input_tokens=usage.get('prompt_tokens'),
           output_tokens=usage.get('completion_tokens'),total_tokens=usage.get('total_tokens'))),
           lastActivity=end['at'],terminal=end['at'],promptChars=len(prompt),outputChars=len(result['text'])))
    return '',result['text']
