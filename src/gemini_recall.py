"""Opt-in, read-only context for Gemini from the desktop Antigravity app."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import stat
import time

from store import flagged, MENTION, SESSION_ID, provider


APP_HOME=Path.home()/'.gemini/antigravity'
_SUMMARIES={'metadata.json','summary.md','memory.md','memory_summary.md','overview.md'}
_MAX_BYTES=512*1024
_SKIP=set('the and for who what this that with was you are our your how did can could about '
          'last time please remember gemini codex antigravity gpt all'.split())
_FILLERS=re.compile('还记得|记得|有没有|你知道|我之前|之前|上次|以前|最近|我们|我的|你的|帮我|'
                    '能不能|一下|什么|怎么|继续|聊过|讨论过|关于|这个|那个|可以|现在|请问|'
                    '看一下|看看|查查|找找|说说|有关|记忆|内容|[了的呢吗吧呀啊？]')


def _topics(question):
    text=_FILLERS.sub(' ',SESSION_ID.sub(' ',MENTION.sub(' ',question[:2048]))).lower()
    tokens=re.findall(r'[a-z][a-z0-9_+-]{2,63}|[\u3400-\u9fff]{2,}',text)
    topics=[]
    for word in tokens:
        if word in _SKIP or word in ('项目','方案','问题','资料','对话','历史','聊天','你好','回答','总结'):
            continue
        topics.append(word)
        if len(word)>4 and not word.isascii():
            # Match topics within longer unsegmented phrases.
            topics.extend(word[i:i+4] for i in range(len(word)-3))
    return list(dict.fromkeys(topics))[:12]


def _snippet(text,topics,limit):
    lower=text.lower()
    hits=[lower.find(t) for t in topics if t in lower]
    if not hits:
        return 0,''
    start=max(0,min(hits)-limit//3)
    return len(hits),text[start:start+limit].strip()


def _item(fd,name,topics):
    """Select only readable text and the user-facing fields of knowledge metadata."""
    if os.name=='nt':
        from windows_runtime import read_document
        file=read_document(fd,[name])
    else:
        file=os.fdopen(os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd),'rb')
    with file as f:
        info=os.fstat(f.fileno())
        if (not stat.S_ISREG(info.st_mode) or (os.name!='nt' and info.st_uid!=os.getuid())
                or info.st_nlink!=1 or info.st_size>_MAX_BYTES):
            return
        raw=f.read(_MAX_BYTES+1)
    if len(raw)>_MAX_BYTES:
        return
    text=raw.decode('utf-8-sig')
    if name=='metadata.json':
        data=json.loads(text)
        if not isinstance(data,dict):
            return
        text='\n'.join(data[k] for k in ('title','summary','description') if isinstance(data.get(k),str))
    if not text.strip() or re.search(r'[\x00\ud800-\udfff]',text) or flagged(text):
        return
    rank,excerpt=_snippet(text,topics,960)
    if rank or name.lower() in _SUMMARIES:
        return rank,info.st_mtime,excerpt or text.strip()[:480]


def _knowledge(topics):
    """Read summaries and relevant knowledge artifacts only, never workspace files."""
    if os.name=='nt':
        return _scan(APP_HOME/'knowledge',topics)
    flags=os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW
    with ExitStack() as stack:
        parent=os.open(APP_HOME.parent,flags)
        stack.callback(os.close,parent)
        app=os.open(APP_HOME.name,flags,dir_fd=parent)
        stack.callback(os.close,app)
        try:
            root=os.open('knowledge',flags,dir_fd=app)
        except FileNotFoundError:
            return []
        stack.callback(os.close,root)
        return _scan(root,topics)


def _scan(root,topics):
    choices=[]
    deadline=time.monotonic()+0.5
    if os.name=='nt':
        from windows_runtime import walk
        entries=((folder.relative_to(root),dirs,names,folder) for folder,dirs,names in walk(root))
    else:
        entries=os.fwalk('.',dir_fd=root,follow_symlinks=False)
    for folder,dirs,names,fd in entries:
        if time.monotonic()>deadline:
            break
        depth=len(Path(folder).parts)
        dirs[:]=sorted(d for d in dirs if not d.startswith('.') and depth<4)
        for name in sorted(names):
            if time.monotonic()>deadline:
                break
            if name.startswith('.') or not (name=='metadata.json' or name.endswith(('.md','.txt'))):
                continue
            try:
                item=_item(fd,name,topics)
                if item:
                    choices.append(item)
            except (OSError,ValueError,RecursionError):
                continue
    return list(dict.fromkeys(s for _,_,s in sorted(choices,reverse=True)))[:8]


def context(job):
    """Only direct user text selects additional knowledge excerpts."""
    if provider(job)!='gemini' or not job.get('gemini_memory'):
        return [],None
    data=job['context']
    question=job.get('question')
    if question is None:
        requests=[m for m in data['public'] if m.get('requested')]
        if data.get('original'):
            requests.append(data['original'])
        elif not requests and not job.get('peer'):
            requests=data['public'][-1:]
        question='\n'.join(m['body'] for m in [*requests,*data.get('mentions',[])] if m.get('sender')=='me')
    if job.get('study'):
        # Never use another assistant's plan, citations or reply to select private knowledge.
        question=job['study']['topic']+'\n'+question
    try:
        items=_knowledge(_topics(question))
    except OSError:
        return [],'Antigravity 知识库不可用'
    return items,(f'已载入 {len(items)} 条 Antigravity 记忆' if items else 'Antigravity 知识库暂无可用记忆')
