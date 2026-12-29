"""Hosted seminars. Queue changes, publication and read cursors commit in one transaction."""
from datetime import datetime
import json
import secrets

import seminar_history
import api_agents as api

from store import DeskError, clean, code, flagged, get_room, now, title_str, MAX_BODY, history_scope, provider
from seminar_protocol import (ROLES, SPEAKERS, WRITERS, labels, REFERENCE, addresses, unquoted,
                              config_patch, default_config, dumps, live_plan, minute, next_stage, parse_object,
                              plan_patch, profile, short_title, stage_actions, TOPIC_ERROR, LEGACY_TOPIC_ERROR)

# turns, attempts, turn_mentions and session_history are shared with the client runner.
# A public message is the only queue entry the recorder needs. At most one is claimed ahead.
SCHEMA=("""
CREATE TABLE IF NOT EXISTS seminar_preferences(
    id INTEGER PRIMARY KEY CHECK(id=1), config TEXT, mode TEXT NOT NULL DEFAULT 'chat',
    chat TEXT, seminar TEXT)
""","INSERT OR IGNORE INTO seminar_preferences(id) VALUES(1)","""
CREATE TABLE IF NOT EXISTS seminars(
    room TEXT PRIMARY KEY REFERENCES rooms ON DELETE CASCADE,
    state TEXT NOT NULL DEFAULT 'planning', prior TEXT, config TEXT NOT NULL, proposed TEXT,
    plan TEXT NOT NULL DEFAULT '{}', schedule TEXT NOT NULL DEFAULT '{}', started INTEGER,
    revision INTEGER NOT NULL DEFAULT 0, recorded INTEGER NOT NULL DEFAULT 0,
    heard INTEGER NOT NULL DEFAULT 0, report TEXT NOT NULL DEFAULT '',
    alerts TEXT NOT NULL DEFAULT '{}')
""","""
CREATE TABLE IF NOT EXISTS seminar_posts(
    message INTEGER PRIMARY KEY REFERENCES messages ON DELETE CASCADE,
    topic TEXT NOT NULL, refs TEXT NOT NULL DEFAULT '[]', decision TEXT NOT NULL DEFAULT '')
""","""
CREATE TABLE IF NOT EXISTS seminar_tasks(
    turn INTEGER PRIMARY KEY REFERENCES turns ON DELETE CASCADE,
    kind TEXT NOT NULL, batch INTEGER NOT NULL DEFAULT 0, through_note INTEGER NOT NULL DEFAULT 0)
""","""
CREATE TABLE IF NOT EXISTS seminar_minutes(
    room TEXT NOT NULL REFERENCES seminars ON DELETE CASCADE, seq INTEGER NOT NULL,
    about INTEGER NOT NULL, note TEXT NOT NULL, PRIMARY KEY(room,seq))
""","CREATE INDEX IF NOT EXISTS minute_revision ON seminar_minutes(room,about,seq)")

JSON_FIELDS=('config','proposed','plan','schedule','alerts')
FIELDS=('state','prior','started','revision','recorded','heard','report',*JSON_FIELDS)


def topic(m):
    p=m['plan']
    return p['agenda'][p['index']-1] if p else '筹备'


def provisional_title(body):
    return title_str(' '.join(body.split())[:38])


def stamp():
    return datetime.now().astimezone().isoformat(timespec='minutes')


def compact_notes(db,rid,after=0):
    return [dict(x) for x in db.execute("""SELECT n.seq,n.about,n.note FROM seminar_minutes n
        WHERE n.room=? AND n.seq>? AND NOT EXISTS(SELECT 1 FROM seminar_minutes newer
        WHERE newer.room=n.room AND newer.about=n.about AND newer.seq>n.seq) ORDER BY n.seq""",(rid,after))]


def current(db,rid):
    row=db.execute('SELECT * FROM seminars WHERE room=?',(rid,)).fetchone()
    if not row:
        raise DeskError('未找到这场研讨。')
    return dict(row,**{k:json.loads(row[k]) if row[k] else None for k in JSON_FIELDS})


def public(db,rid,seq):
    row=db.execute("""SELECT m.seq,m.sender,m.body,p.topic FROM messages m JOIN seminar_posts p
        ON m.id=p.message WHERE m.room=? AND m.seq=? AND m.status='sent'""",(rid,seq)).fetchone()
    if not row:
        raise DeskError('引用的公开原文不存在。')
    return dict(row)


def present(db,rid,mid):
    row=db.execute("""SELECT m.seq,m.sender,m.body,p.topic,p.refs FROM messages m JOIN seminar_posts p
        ON m.id=p.message WHERE m.room=? AND m.id=? AND m.status IN ('sent','brief')""",(rid,mid)).fetchone()
    if not row:
        raise DeskError('未找到原消息。')
    result=dict(row)
    ids=json.loads(result.pop('refs'))
    if ids:
        result['quotes']=[public(db,rid,s) for s in ids]
    if row['sender']=='me':
        result['requested']=True
    return result


class Seminar:
    def __init__(self,store,db):
        self.store=store
        self.models=None
        self.balances={}
        for sql in SCHEMA:
            db.execute(sql)

    def catalog(self):
        if self.models is None:
            from agents import catalog
            self.models=catalog()
        return self.models

    def preferences(self,db):
        row=dict(db.execute('SELECT * FROM seminar_preferences').fetchone())
        row['config']=json.loads(row['config']) if row['config'] else default_config(self.catalog())
        config=row['config']
        if 'agents' not in config:
            config['agents']=api.profiles()
            for role in reversed(WRITERS):
                person=config['people'][role]
                config['agents'][person['provider']]['specialty']=person['specialty']
        # Upgrade only inherited text in global preferences. Leave all room
        # snapshots alone, and respect even an old phrase explicitly saved later.
        revision=config.pop('_abilityRevision',0)
        for stock in api.SPECIALTY_HISTORY[revision:]:
            for engine,agent in config['agents'].items():
                if engine in stock and agent.get('specialty')==stock[engine]:
                    agent['specialty']=api.DEFAULTS[engine]
            for role in WRITERS:
                person=config['people'][role]
                engine=person['provider']
                if engine in stock and person.get('specialty')==stock[engine]:
                    person['specialty']=config['agents'][engine]['specialty']
        return row

    def select(self,mode,rid):
        if mode not in ('chat','seminar'):
            raise DeskError('请选择界面。')
        with self.store.db(True) as db:
            if rid:
                rid=get_room(db,rid)['id']
                if self.exists(db,rid)!=(mode=='seminar'):
                    raise DeskError('会话与所选模式不符。')
            db.execute('UPDATE seminar_preferences SET mode=?,'+mode+'=? WHERE id=1',(mode,rid))

    def defaults(self,value):
        with self.store.db(True) as db:
            config=config_patch(default_config(self.catalog()),value,self.catalog())
            config['_abilityRevision']=len(api.SPECIALTY_HISTORY)
            db.execute('UPDATE seminar_preferences SET config=? WHERE id=1',(dumps(config),))

    @staticmethod
    def exists(db,rid):
        return bool(db.execute('SELECT 1 FROM seminars WHERE room=?',(rid,)).fetchone())

    def set_history(self,rid,revision,people):
        """Only the local picker can change history grants. They apply across all topics."""
        if not isinstance(people,dict) or set(people)!=set(SPEAKERS):
            raise DeskError('请核对本场历史查阅设置。')
        with self.store.db(True) as db:
            m=current(db,rid)
            if type(revision) is not int or m['revision']!=revision or get_room(db,rid)['archived']:
                raise DeskError('研讨设置已更新，请刷新。')
            for who,item in people.items():
                person=(m['proposed'] or m['config'])['people'][who]
                if (not isinstance(item,dict) or set(item)!={'provider','history'}
                        or item['provider']!=person['provider']):
                    raise DeskError('参会成员已变更，请刷新。')
                scope=seminar_history.scopes(item['history'],person['provider'])
                if person['provider'] in api.API and scope!=seminar_history.OFF:
                    raise DeskError('API 成员不能读取本机历史。')
                for cfg in (m['config'],m['proposed']):
                    if not cfg:
                        continue
                    member=cfg['people'][who]
                    grant=scope if member['provider']==person['provider'] else seminar_history.OFF
                    if grant!=member.get('history',seminar_history.OFF):
                        member['history']=grant
                        # Cycling a setting off and back on cannot resurrect a prior session.
                        m['alerts']['history_'+who]=secrets.token_hex(12)
            m['revision']+=1
            self.save(db,m,False)

    def history_allowed(self,job,source):
        """Recheck the running attempt, its provider and current role-specific grants."""
        who=job['role']
        if who not in SPEAKERS or source not in (provider(job),'desk'):
            return False
        with self.store.db() as db:
            row=db.execute("""SELECT s.config,s.alerts,a.codex_history FROM attempts a
                JOIN turns t ON t.id=a.turn JOIN seminars s ON s.room=t.room JOIN rooms r ON r.id=t.room
                WHERE a.id=? AND t.id=? AND t.room=? AND t.role=? AND a.ended IS NULL
                AND t.state='running' AND s.state!='stopped' AND r.archived=0""",
                (job['attempt'],job['id'],job['room'],who)).fetchone()
            if not row:
                return False
            member=json.loads(row['config'])['people'][who]
            allowed=seminar_history.grants(member)
            epoch=json.loads(row['alerts']).get('history_'+who)
            return (member['provider']==provider(job) and source in allowed and allowed==job.get('history')
                    and row['codex_history']==seminar_history.session_key(allowed,epoch))

    def members(self,rid,revision,value):
        with self.store.db(True) as db:
            m=current(db,rid)
            if (m['state']!='planning' or revision!=m['revision'] or
                    db.execute('SELECT 1 FROM messages WHERE room=?',(rid,)).fetchone()):
                raise DeskError('成员只能在第一次发言前修改。')
            base=m['config']
            if not any(p['provider']=='custom' for p in base['people'].values()):
                base=dict(base,agents=self.preferences(db)['config']['agents'])
            m['config']=config_patch(base,dict(people=value),self.catalog())
            m['revision']+=1
            self.save(db,m)

    def create(self):
        rid,t=code(),now()
        with self.store.db(True) as db:
            config=self.preferences(db)['config']
            db.execute("""INSERT INTO rooms(id,title,created,updated,peer_mode,policy,search,commands)
                       VALUES(?,'新研讨',?,?,'off','review',0,0)""",(rid,t,t))
            db.execute('INSERT INTO seminars(room,config) VALUES(?,?)',(rid,dumps(config)))
            db.execute("UPDATE seminar_preferences SET mode='seminar',seminar=?",(rid,))
        return rid

    def save(self,db,m,activity=True):
        db.execute('UPDATE seminars SET '+','.join(k+'=?' for k in FIELDS)+' WHERE room=?',
                   [dumps(m[k]) if k in JSON_FIELDS and m[k] is not None else m[k] for k in FIELDS]+[m['room']])
        self.store.touch(db,m['room'],activity)

    def view(self,db,rid):
        m=current(db,rid)
        m['phased']=bool(stage_actions(m['plan'].get('agenda')))
        m['minutes']=compact_notes(db,rid)
        m['posts']=[dict(x,refs=json.loads(x['refs'])) for x in db.execute("""SELECT p.* FROM seminar_posts p
                    JOIN messages g ON p.message=g.id WHERE g.room=? ORDER BY p.message""",(rid,))]
        m['tasks']=[dict(x) for x in db.execute("""SELECT s.turn,s.kind,s.batch FROM seminar_tasks s
                    JOIN turns t ON s.turn=t.id WHERE t.room=? ORDER BY t.id""",(rid,))]
        return m

    @staticmethod
    def _active(db,rid,role):
        return db.execute("""SELECT * FROM turns WHERE room=? AND role=? AND question IS NULL
            AND state IN ('running','queued') ORDER BY (state='running') DESC,id LIMIT 1""",(rid,role)).fetchone()

    def _enqueue(self,db,m,role,origin,kind='direct',batch=0,question=None,reference=None):
        rid=m['room']
        member=m['config']['people'][role]
        if question is None:
            busy=self._active(db,rid,role)
            if busy:
                delivery=('merged' if busy['state']=='queued' else
                          'waiting' if member['provider']!='codex' or db.execute(
                              "SELECT 1 FROM turn_mentions WHERE turn=? AND delivery='waiting'",(busy['id'],)).fetchone()
                          else 'pending')
                db.execute('INSERT OR IGNORE INTO turn_mentions VALUES(?,?,?)',(busy['id'],origin,delivery))
                return busy['id']
        t=now()
        seq=get_room(db,rid)['seq']
        if role=='scribe':
            seq=m['recorded']+1
        tid=db.execute("""INSERT INTO turns(room,role,profile,origin,upto,question,reference,created,updated)
                       VALUES(?,?,?,?,?,?,?,?,?)""",(rid,role,dumps(profile(member)),origin,seq,question,reference,t,t)).lastrowid
        db.execute('INSERT INTO seminar_tasks(turn,kind,batch) VALUES(?,?,?)',(tid,kind,batch))
        return tid

    def _record_next(self,db,m):
        rid=m['room']
        if m['state']=='stopped' or self._active(db,rid,'scribe'):
            return
        row=db.execute("""SELECT id FROM messages WHERE room=? AND status='sent' AND seq=?""",
                       (rid,m['recorded']+1)).fetchone()
        if row and not db.execute("SELECT 1 FROM turns WHERE origin=? AND role='scribe'",(row[0],)).fetchone():
            self._enqueue(db,m,'scribe',row[0],'record')

    def post(self,db,m,sender,body,*,nonce=None,task='direct',refs=None,reason='',batch=0):
        """Route by explicit address, never by whether a peer might have something to add."""
        rid=m['room']
        prep=m['state'] in ('planning','ready')
        clean(body,160000)
        if flagged(body) or flagged(reason):
            raise DeskError('消息疑似包含密钥，已拦下。请移除后重发。')
        targets=addresses(body,m['config'])-{sender}
        if sender=='me' or batch:
            m['alerts'].pop('stalled',None)
        if m['state']=='finished':
            targets=set()
        elif prep:
            targets={'chair'} if sender=='me' else set()
        elif sender=='me' and not targets:
            targets={'chair'}
        inline=list(dict.fromkeys(int(v) for v in REFERENCE.findall(unquoted(body))))[:12]
        if refs is None:
            refs=[]
        if not isinstance(refs,list) or len(refs)>12 or any(type(s) is not int for s in refs):
            raise DeskError('一次最多引用 12 条群聊原文。')
        refs=list(dict.fromkeys(refs))
        for seq in inline:
            if seq not in refs and db.execute("SELECT 1 FROM messages WHERE room=? AND seq=?",(rid,seq)).fetchone():
                if len(refs)==12:
                    raise DeskError('一次最多引用 12 条群聊原文。')
                refs.append(seq)
        for seq in refs:
            public(db,rid,seq)
        seq=None if prep else get_room(db,rid)['seq']+1
        t=now()
        mid=db.execute("""INSERT INTO messages(room,sender,target,body,created,status,seq,released,nonce)
                    VALUES(?,?,?,?,?,?,?,?,?)""",(rid,sender,','.join(sorted(targets)),body,t,
                    'brief' if prep else 'sent',seq,t,nonce)).lastrowid
        db.execute('INSERT INTO seminar_posts VALUES(?,?,?,?)',(mid,topic(m),dumps(refs),reason))
        if seq:
            db.execute('UPDATE rooms SET seq=? WHERE id=?',(seq,rid))
        for who in sorted(targets):
            self._enqueue(db,m,who,mid,task,batch)
        if seq:
            self._record_next(db,m)
        return mid

    def send(self,rid,body,nonce=None,refs=None):
        body=clean(body,MAX_BODY)
        if nonce is not None:
            clean(nonce,96,'消息标识')
        with self.store.db(True) as db:
            room=get_room(db,rid)
            m=current(db,rid)
            if nonce:
                old=db.execute("SELECT id,body FROM messages WHERE room=? AND sender='me' AND nonce=?",(rid,nonce)).fetchone()
                if old:
                    if old['body']!=body:
                        raise DeskError('这条消息标识已使用。')
                    return old['id']
            if room['archived'] or m['state'] not in ('planning','ready','live'):
                raise DeskError('本场研讨已停止或结束。')
            if m['state']=='ready':
                m['state']='planning'
            if room['title']=='新研讨' and not db.execute('SELECT 1 FROM messages WHERE room=?',(rid,)).fetchone():
                db.execute('UPDATE rooms SET title=? WHERE id=?',(provisional_title(body),rid))
            mid=self.post(db,m,'me',body,nonce=nonce,refs=refs)
            self.save(db,m)
            return mid

    def aside(self,rid,role,question,reference):
        clean(question,MAX_BODY)
        if role not in SPEAKERS or flagged(question):
            raise DeskError('请选择成员，并移除敏感信息。')
        with self.store.db(True) as db:
            m=current(db,rid)
            if m['state']=='stopped' or get_room(db,rid)['archived'] or (not m['started'] and role!='chair'):
                raise DeskError('当前不能向这位成员提问。')
            if reference is not None and (type(reference) is not int or not db.execute(
                    "SELECT 1 FROM messages WHERE room=? AND id=? AND status='sent'",(rid,reference)).fetchone()):
                raise DeskError('只能引用本场公开消息。')
            if db.execute("""SELECT 1 FROM turns WHERE room=? AND role=? AND question IS NOT NULL
                           AND state IN ('queued','running')""",(rid,role)).fetchone():
                raise DeskError('请等待本次侧边回复。')
            tid=self._enqueue(db,m,role,None,'side',question=question,reference=reference)
            self.save(db,m,False)
            return tid

    def _drafts(self,db,m,message,reason=''):
        plan=m['plan']
        batch=get_room(db,m['room'])['seq']+1
        m['schedule']=dict(kind='draft',pending=['a','b'],batch=batch)
        names=labels(m['config'])
        body=(f"@{names['a']} @{names['b']}　{message}\n\n**{topic(m)}**\n\n目标　{plan['goal']}\n\n"
              f"{names['a']}　{plan['assignments']['a']}\n\n{names['b']}　{plan['assignments']['b']}\n\n请各自独立调研，在群里提交初稿，只点名主持人。")
        if plan['materials']:
            body+='\n\n**开题材料**\n\n'+plan['materials']
        return self.post(db,m,'chair',body,task='draft',batch=batch,reason=reason)

    def start(self,rid,revision):
        with self.store.db(True) as db:
            m=current(db,rid)
            room=get_room(db,rid)
            if (m['state']!='ready' or type(revision) is not int or revision!=m['revision']
                    or self._active(db,rid,'chair') or room['archived']):
                raise DeskError('计划已变动或仍在调整，请核对最新安排。')
            # Replace only the generated placeholder, including plans saved by older versions.
            first=db.execute("""SELECT body FROM messages WHERE room=? AND status='brief' AND sender='me'
                                ORDER BY id LIMIT 1""",(rid,)).fetchone()
            candidate=m['alerts'].pop('pending_title',None)
            if first and room['title']==provisional_title(first['body']):
                db.execute('UPDATE rooms SET title=? WHERE id=?',(short_title(candidate,m['plan']),rid))
            m.update(state='live',started=now(),config=m['proposed'] or m['config'],proposed=None)
            self._drafts(db,m,'计划已经确认，开始独立调研。')
            self.save(db,m)

    def decide(self,rid,revision,allow):
        with self.store.db(True) as db:
            m=current(db,rid)
            if (m['state']!='live' or not m['proposed'] or type(revision) is not int
                    or m['revision']!=revision or type(allow) is not bool):
                raise DeskError('本次授权请求已经变更。')
            if allow:
                changed={k for k in SPEAKERS if m['config']['people'][k]!=m['proposed']['people'][k]}
                for t in db.execute("SELECT role FROM turns WHERE room=? AND state IN ('queued','running')",(rid,)):
                    if t['role'] in changed or m['schedule'].get('kind')=='experiment':
                        raise DeskError('相关成员仍在工作，请在本轮结束后确认变更。')
                m['config']=m['proposed']
            m['proposed']=None
            self.post(db,m,'system','@主持人　用户'+('已批准变更，请依据新权限继续。' if allow else '保留原授权，请按原范围继续。'))
            self.save(db,m)

    def _dispatch(self,db,m,message,reason=''):
        schedule=m['schedule']
        role=schedule['pending'][0]
        kind=schedule['kind']
        # A direct answer may still be in flight. Release the actual floor call only when free.
        if self._active(db,m['room'],role):
            schedule['next_message']=message
            return None
        sender='chair' if reason or not schedule.get('continued') else 'system'
        return self.post(db,m,sender,'@'+labels(m['config'])[role]+'　'+message,task=kind,batch=schedule['batch'],reason=reason)

    @staticmethod
    def _done(db,t,answer=None,reply=None,error=''):
        db.execute("""UPDATE turns SET state=?,updated=?,answer=?,reply=?,error=? WHERE id=?""",
                   ('failed' if error else 'done',now(),answer,reply,error,t['id']))

    def _speaker(self,db,m,t,task,body):
        role=t['role']
        schedule=m['schedule']
        scheduled=bool(task['batch'] and schedule.get('batch')==task['batch'] and role in schedule['pending'])
        more=False
        if scheduled:
            pending=schedule['pending']
            pending.remove(role)
            more=bool(pending)
            need_chair=task['kind']=='draft' or not more
            if need_chair and 'chair' not in addresses(body,m['config']):
                body='@主持人　'+body
            if task['kind']=='draft' and addresses(body,m['config'])-{'chair'}:
                raise DeskError('独立初稿只允许点名主持人，请重试。')
            if not more:
                m['schedule']={}
            elif task['kind']!='draft' and 'chair' in addresses(body,m['config']):
                schedule['awaiting_decision']=True
        post=self.post(db,m,role,body)
        self._done(db,t,answer=post)
        if scheduled and more and task['kind']!='draft':
            schedule['continued']=True
            if task['kind']=='experiment':
                schedule['kind']='verify'
                message='请独立复核刚才的实验结果、证据和局限，向主持人汇报。'
            else:
                message='按照主持人的安排继续讨论，交叉核验上一位的观点。'
                if len(schedule['pending'])==1:
                    message+='请汇总本阶段结论与未决问题，向主持人汇报。'
            if not schedule.get('awaiting_decision'):
                self._dispatch(db,m,message)

    def _chair(self,db,m,t,body,original_title):
        rid=m['room']
        result=parse_object(body)
        action=result.get('action')
        message=result.get('message','')
        if action!='wait' or message!='':
            message=clean(message,12000,'主持人发言')
        reason=result.get('reason','')
        if reason!='':
            reason=clean(reason,1800,'调整原因')
        if flagged(body):
            raise DeskError('主持人输出疑似包含密钥，已拦下。')
        if m['state'] in ('planning','ready'):
            if action=='plan':
                patch=result.get('plan')
                nested=patch.pop('title',None) if isinstance(patch,dict) else None
                m['plan']=plan_patch(m['plan'],patch)
                m['alerts']['pending_title']=short_title(result.get('title',nested),m['plan'])
                m['proposed']=config_patch(m['proposed'] or m['config'],result.get('config',{}),self.catalog(),True)
                # Further user input may already be waiting for the next turn.
                m['state']='planning' if self._undelivered(db,t) else 'ready'
                m['revision']+=1
            elif action!='wait' or not message:
                raise DeskError('开会前需要用户确认计划。')
            return self.post(db,m,'chair',message,reason=reason)
        if self._undelivered(db,t):
            # Nothing proposed against an outdated request may change the agenda or close the room.
            return None if action=='wait' else self.post(db,m,'system','主持人有待送达的补充，暂缓执行本次安排。')
        # Drafts and timer reminders cannot rename the room. A manual edit made while
        # the chair was answering also takes precedence over the pending answer.
        if 'title' in result and db.execute("""SELECT 1 FROM messages WHERE room=? AND sender='me'
                AND (id=? OR id IN (SELECT message FROM turn_mentions WHERE turn=?))""",
                (rid,t['origin'],t['id'])).fetchone():
            db.execute('UPDATE rooms SET title=? WHERE id=? AND title=?',(title_str(result['title']),rid,original_title))
        if action=='permissions':
            change=config_patch(m['config'],result.get('config'),self.catalog(),True)
            if any(profile(change['people'][w])!=profile(m['config']['people'][w]) for w in ROLES):
                raise DeskError('参会人员和模型在本场固定。')
            if addresses(message,m['config']):
                raise DeskError('请先处理最新补充，再单独申请权限变更。')
            m.update(proposed=change,revision=m['revision']+1)
            return self.post(db,m,'chair',message,reason=reason)
        if 'config' in result:
            raise DeskError('变更授权需要单独提出申请并由用户确认。')
        active=any(self._active(db,rid,w) for w in WRITERS)
        if active and action in ('discuss','finish','experiment','topic'):
            m['alerts']['awaiting_members']=True
            return self.post(db,m,'system','讨论者还有在途任务，待完成后再由主持人安排下一步。')
        if 'plan' in result:
            m['plan']=live_plan(m['plan'],result['plan'],action,m['schedule'])
        m['alerts'].pop('awaiting_members',None)
        if action=='read':
            refs=result.get('refs')
            if db.execute('SELECT 1 FROM seminar_posts WHERE message=? AND refs=?',(t['origin'],dumps(refs))).fetchone():
                raise DeskError('主持人已收到相同的引用，已暂停重复调取。')
            if not isinstance(refs,list) or not refs:
                raise DeskError('请指定要核对的原文。')
            return self.post(db,m,'system','@主持人　按要求调取群聊原文 '+ ' '.join(
                '[#'+str(s)+']' for s in refs if type(s) is int),refs=refs,task='read')
        if action=='wait':
            if addresses(message,m['config']) & set(WRITERS):
                raise DeskError('等待期间无需重复点名讨论者。')
            answer=self.post(db,m,'chair',message,reason=reason) if message else None
            if active and (not m['schedule'] or m['schedule'].get('awaiting_decision')):
                m['alerts']['awaiting_members']=True
            elif not active and m['schedule'].pop('awaiting_decision',False):
                self._dispatch(db,m,'请延续主持人的安排，独立核验上一位的结果并汇报。')
            elif not active and not m['schedule'] and not m['proposed'] and not message:
                # The last draft may have arrived as a steer just before the chair finished waiting.
                if db.execute("SELECT 1 FROM seminar_tasks WHERE turn=? AND kind='continue'",(t['id'],)).fetchone():
                    raise DeskError('主持人尚未安排下一步，请重试或发消息给主持人。')
                return self.post(db,m,'system','@主持人　目前没有在途任务，请安排下一步、明确向用户提问或提交报告。',task='continue')
            return answer
        if m['schedule'].get('awaiting_decision') and not reason:
            raise DeskError('还有未完成的发言，请说明调整原因或继续核验。')
        if action=='finish':
            m.update(state='finished',proposed=None,report=clean(result.get('report'),160000,'完整报告'),schedule={})
            return self.post(db,m,'chair',message,reason=reason)
        if action=='retry':
            role=result.get('assignee')
            if role not in WRITERS or addresses(message,m['config'])-{role}:
                raise DeskError('请指出要重试的成员。')
            failed=db.execute("""SELECT t.*,s.kind,s.batch FROM turns t JOIN seminar_tasks s ON t.id=s.turn
                              WHERE room=? AND role=? AND question IS NULL ORDER BY t.id DESC LIMIT 1""",(rid,role)).fetchone()
            if not failed or failed['state']!='failed' or failed['kind']=='experiment':
                raise DeskError('不能自动重做已执行或可能产生副作用的任务。')
            if failed['batch'] and failed['batch']!=m['schedule'].get('batch'):
                raise DeskError('本次任务已被取代。')
            retries='retry-'+role+'-'+str(failed['batch'])
            if m['alerts'].get(retries):
                raise DeskError('这项任务已补试过一次，请检查接入或手动重试。')
            m['alerts'][retries]=True
            return self.post(db,m,'chair','@'+labels(m['config'])[role]+'　'+message,task=failed['kind'],batch=failed['batch'],reason=reason)
        if action=='topic':
            return self._drafts(db,m,message,reason)
        if m['schedule'].get('kind')=='draft':
            raise DeskError('请等待两份独立初稿，或安排缺席者补交。')
        batch=get_room(db,rid)['seq']+1
        if action=='discuss':
            order=result.get('order')
            if (not isinstance(order,list) or not order or len(order)>128 or any(x not in WRITERS for x in order)
                    or any(a==b for a,b in zip(order,order[1:]))):
                raise DeskError('请主持人明确 A、B 的交替发言顺序。')
            m['schedule']=dict(kind='speak',pending=order,batch=batch)
            message+='\n\n发言顺序　'+' → '.join(labels(m['config'])[w] for w in order)
        elif action=='experiment':
            who=result.get('assignee')
            config=m['config']
            if (who not in WRITERS or not config['experiments'] or not config['people'][who]['commands']
                    or type(result.get('gpu',False)) is not bool or result.get('gpu') and not config['gpu']):
                raise DeskError('实验或显卡超出本场授权，未执行。请改派允许的任务。')
            other='a' if who=='b' else 'b'
            m['schedule']=dict(kind='experiment',pending=[who,other],batch=batch,gpu=result.get('gpu',False))
        else:
            raise DeskError('无法识别主持人的安排，请重试。')
        if addresses(message,m['config'])-{m['schedule']['pending'][0]}:
            raise DeskError('本轮发言与安排的收件人不一致。')
        return self._dispatch(db,m,message,reason)

    @staticmethod
    def _undelivered(db,t):
        return db.execute("""SELECT x.message FROM turn_mentions x WHERE x.turn=?
                           AND x.delivery IN ('waiting','pending') ORDER BY x.message""",(t['id'],)).fetchall()

    def _supplements(self,db,m,t):
        rows=self._undelivered(db,t)
        if not rows:
            return
        tid=self._enqueue(db,m,t['role'],rows[0][0],'followup')
        db.execute("""UPDATE turn_mentions SET turn=?,delivery='next' WHERE turn=?
                   AND delivery IN ('waiting','pending')""",(tid,t['id']))

    def finish(self,db,t,job,body,error,disconnected):
        rid,who=t['room'],t['role']
        m=current(db,rid)
        task=db.execute('SELECT * FROM seminar_tasks WHERE turn=?',(t['id'],)).fetchone()
        if error:
            self._done(db,t,error=error[:350])
            if who=='scribe' and disconnected and db.execute(
                    'SELECT count(*) FROM attempts WHERE turn=?',(t['id'],)).fetchone()[0]==1:
                # A new native conversation can reconstruct just the notes plus the missing post.
                db.execute("UPDATE turns SET state='queued',stage='重新连接记录员',error='' WHERE id=?",(t['id'],))
                self.save(db,m,False)
                return 'retry'
            if who in WRITERS and not t['question'] and m['state']=='live':
                self.post(db,m,'system',f"@主持人　{labels(m['config'])[who]} 的任务未完成。{error[:180]} 请判断如何继续。")
            self._supplements(db,m,t)
        elif t['question'] is not None:
            self._done(db,t,reply=clean(body,160000))
        elif who=='scribe':
            seq=t['upto']
            if seq!=m['recorded']+1:
                raise DeskError('记录位置已变化，请刷新。')
            about,note=minute(body,seq)
            if flagged(note):
                raise DeskError('纪要疑似含敏感信息，已拦下。')
            if note:
                db.execute('INSERT INTO seminar_minutes VALUES(?,?,?,?)',(rid,seq,about,note))
            m['recorded']=seq
            self._done(db,t)
            self._record_next(db,m)
        elif who=='chair':
            # Close the turn before a read request can enqueue its own continuation.
            self._done(db,t)
            answer=self._chair(db,m,t,body,job['context']['title'])
            db.execute('UPDATE turns SET answer=? WHERE id=?',(answer,t['id']))
            m['heard']=max(m['heard'],task['through_note'])
            self._supplements(db,m,t)
        else:
            self._speaker(db,m,t,task,clean(body,160000))
            self._supplements(db,m,t)
            schedule=m['schedule']
            if schedule.get('next_message') and schedule['pending'][0]==who and not self._active(db,rid,who):
                self._dispatch(db,m,schedule.pop('next_message'))
            if m['alerts'].get('awaiting_members') and not any(self._active(db,rid,w) for w in WRITERS):
                m['alerts'].pop('awaiting_members')
                if not self._active(db,rid,'chair'):
                    self.post(db,m,'system','@主持人　讨论者已完成在途任务，请结合最新进展继续安排。')
        self.save(db,m,who!='scribe' and not t['question'])
        if m['state']=='finished' and not t['question']:
            if m['recorded']==get_room(db,rid)['seq']:
                return 'release_group'
            if who=='chair':
                return 'release_speakers'

    def stop(self,db,rid):
        m=current(db,rid)
        if m['state']=='stopped' or (m['state']!='live' and not db.execute(
                "SELECT 1 FROM turns WHERE room=? AND state IN ('queued','running')",(rid,)).fetchone()):
            return
        m.update(prior=m['state'],state='stopped')
        db.execute("""UPDATE turns SET state='paused',updated=? WHERE room=? AND state IN ('queued','running')""",(now(),rid))
        self.save(db,m,False)

    def operate(self,rid,op,tid=None):
        with self.store.db(True) as db:
            m=current(db,rid)
            if op=='stop':
                return self.stop(db,rid)
            if get_room(db,rid)['archived']:
                raise DeskError('请先恢复已归档的研讨。')
            if op=='resume' and m['state']=='stopped':
                m.update(state=m['prior'],prior=None)
                db.execute("""UPDATE turns SET state='queued',stage='',updated=? WHERE room=? AND state='paused'""",(now(),rid))
                self._record_next(db,m)
            elif op=='retry' and type(tid) is int and m['state']!='stopped':
                row=db.execute("""SELECT t.*,s.batch FROM turns t JOIN seminar_tasks s ON s.turn=t.id
                               WHERE t.id=? AND t.room=? AND t.state='failed'""",(tid,rid)).fetchone()
                if not row or (not row['question'] and row['role']!='scribe' and
                    (m['state']=='finished' or row['batch'] and row['batch']!=m['schedule'].get('batch'))) or db.execute(
                        """SELECT 1 FROM turns WHERE room=? AND role=? AND (question IS NOT NULL)=?
                           AND (state IN ('queued','running') OR id>?)""",(rid,row['role'],row['question'] is not None,tid)).fetchone():
                    raise DeskError('这次任务已被后续安排取代。')
                # Preserve only this local validation signal until claim, never arbitrary client errors.
                hint=row['role']=='chair' and not row['question'] and row['error'] in (TOPIC_ERROR,LEGACY_TOPIC_ERROR)
                db.execute("UPDATE turns SET state='queued',stage='',error=?,updated=? WHERE id=?",
                           (TOPIC_ERROR if hint else '',now(),tid))
            else:
                raise DeskError('本场状态已变化，请刷新。')
            self.save(db,m,False)

    @staticmethod
    def interrupt(db):
        db.execute("""UPDATE seminars SET prior=state,state='stopped' WHERE state!='stopped'
                   AND (state='live' OR room IN (SELECT room FROM turns WHERE state IN ('queued','running')))""")
        db.execute("""UPDATE rooms SET version=version+1 WHERE id IN (SELECT room FROM seminars WHERE state='stopped')""")
        db.execute("""UPDATE turns SET state='paused',updated=? WHERE room IN (SELECT room FROM seminars)
                   AND state IN ('queued','running')""",(now(),))

    @staticmethod
    def _previous(db,t):
        row=db.execute("""SELECT a.id AS attempt,a.profile,a.state,a.codex_memory,a.gemini_memory,
            a.codex_history,t.id,t.upto,h.native,h.totals FROM turns t JOIN attempts a ON a.turn=t.id
            LEFT JOIN session_history h ON h.attempt=a.id WHERE t.room=? AND t.role=?
            AND (t.question IS NOT NULL)=? ORDER BY a.id DESC LIMIT 1""",
            (t['room'],t['role'],t['question'] is not None)).fetchone()
        return dict(row) if row else None

    def _context(self,db,m,t,task,prev):
        rid,who=m['room'],t['role']
        if t['question'] is not None:
            data=dict(public=[],question=t['question'])
            if t['reference']:
                data['quote']=present(db,rid,t['reference'])
            if not prev:
                data['private']=[dict(r) for r in db.execute("""SELECT question,reply FROM turns
                    WHERE room=? AND role=? AND question IS NOT NULL AND state='done' ORDER BY id DESC LIMIT 8""",
                    (rid,who))][::-1]
            return data
        if who=='scribe':
            data=dict(public=[public(db,rid,t['upto'])])
            if not prev and m['recorded']:
                data['minutes']=compact_notes(db,rid)
                data['recorded']=m['recorded']
            return data
        required={t['origin']}
        required.update(x[0] for x in db.execute('SELECT message FROM turn_mentions WHERE turn=?',(t['id'],)))
        data=dict(task=task['kind'],public=[],state=m['state'],topic=topic(m),plan=m['plan'])
        if who=='chair':
            config=m['config'] if m['started'] else m['proposed'] or m['config']
            if m['started']:
                stage=next_stage(m['plan'])
                if stage:
                    data['next_stage']=stage
                if t['error']==TOPIC_ERROR:
                    data['retry_hint']='上次议程调整未执行。请按现有初稿继续，同题推进可使用 next_stage，其他情况保持原序号。真正换题才用 topic。'
            if prev and m['plan']:
                # The chair wrote this brief. The original is needed again only on a rebuild.
                data['plan']={k:v for k,v in m['plan'].items() if k!='materials'}
            # Keep local project and conversation identifiers out of all model prompts.
            brief=dict(experiments=config['experiments'],gpu=config['gpu'],people={k:{key:v for key,v in member.items() if key!='history'}
                                      for k,member in config['people'].items()})
            data.update(config=brief,title=get_room(db,rid)['title'],names=labels(config),authorization_pending=bool(m['proposed'] and m['started']),
                        schedule=m['schedule'],clock=stamp(),
                        elapsed_minutes=(now()-m['started'])//60000 if m['started'] else 0,
                        quotas=self._quota(m),recorded=m['recorded'],
                        minutes=compact_notes(db,rid,m['heard'] if prev else 0))
            if not prev:
                # Only explicit user instructions and the chair's own decisions survive a rebuild.
                data['commission']=[dict(r) for r in db.execute("""SELECT m.seq,m.body FROM messages m
                    WHERE m.room=? AND m.sender='me' AND (m.status='brief' OR instr(m.target,'chair')>0)
                    AND m.id<? ORDER BY m.id""",(rid,t['origin']))]
                data['decisions']=[dict(r) for r in db.execute("""SELECT g.seq,p.decision FROM seminar_posts p
                    JOIN messages g ON p.message=g.id WHERE g.room=? AND p.decision!='' ORDER BY g.id""",(rid,))]
            if not m['started']:
                data['models']={k:[dict(model=x['model'],levels=x['levels']) for x in v] for k,v in dict(self.catalog(),**api.models_for(config.get('agents',api.profiles()))).items()}
                if config['people']['chair']['provider'] in api.API:
                    data['replies']=[r[0] for r in db.execute("SELECT body FROM messages WHERE room=? AND sender='chair' AND status='brief' ORDER BY id DESC LIMIT 8",(rid,))][::-1]
            data['public']=[present(db,rid,mid) for mid in sorted(required)]
            db.execute('UPDATE seminar_tasks SET through_note=? WHERE turn=?',(m['recorded'],t['id']))
            return data
        # The signed-off materials already travel in the public opening. Don't duplicate them
        # on each speaker turn or expose the chair's working notes to other sessions.
        data['plan']={k:v for k,v in m['plan'].items() if k not in ('materials','open','findings')}
        data.update(last=len(m['schedule'].get('pending',()))==1,
                    specialty=m['config']['people'][who]['specialty'],
                    gpu=m['config']['gpu'] if m['schedule'].get('gpu') and task['kind']=='experiment' else '')
        # The cursor is the snapshot at start, never the sequence of the most recent steer.
        # Unmentioned messages between two steers remain unread until the next regular turn.
        delivered=set()
        quoted=set()
        if prev:
            for row in db.execute("""SELECT x.message,p.refs FROM turn_mentions x
                JOIN attempts a ON a.turn=x.turn JOIN session_history h ON h.attempt=a.id
                JOIN messages g ON x.message=g.id JOIN seminar_posts p ON g.id=p.message
                WHERE h.native=? AND g.room=? AND g.seq>? AND x.delivery IN ('steer','merged','next')""",
                (prev['native'],rid,prev['upto'])):
                delivered.add(row['message'])
                quoted.update(json.loads(row['refs']))
        for mid in required:
            quoted.update(json.loads(db.execute('SELECT refs FROM seminar_posts WHERE message=?',(mid,)).fetchone()[0]))
        for row in db.execute("""SELECT id,sender,seq,body FROM messages WHERE room=? AND status='sent'
                              AND seq>? AND seq<=? ORDER BY seq""",(rid,prev['upto'] if prev else 0,t['upto'])):
            if row['id'] in required:
                item=present(db,rid,row['id'])
                item['addressed']=True
                data['public'].append(item)
                required.remove(row['id'])
            elif row['seq'] not in quoted and (not prev or (row['sender']!=who and row['id'] not in delivered)):
                data['public'].append(dict(seq=row['seq'],sender=row['sender'],body=row['body']))
        for mid in sorted(required):
            data['public'].append(dict(present(db,rid,mid),addressed=True))
        return data

    def claim(self,db,row):
        t=dict(row)
        rid,who=t['room'],t['role']
        m=current(db,rid)
        task=db.execute('SELECT * FROM seminar_tasks WHERE turn=?',(t['id'],)).fetchone()
        member=m['config']['people'][who]
        private=t['question'] is not None
        scope='side' if private else 'group'
        if who!='scribe':
            # Both independent drafters see the same starting board even if one worker starts late.
            t['upto']=task['batch'] if task['kind']=='draft' else t['current_seq']
        commands=bool(task['kind']=='experiment' and member['commands'] and m['config']['experiments'])
        codex=member['memory'] and member['provider']=='codex'
        gemini=member['memory'] and member['provider']=='gemini'
        allowed=seminar_history.grants(member) if who in SPEAKERS else {}
        key=seminar_history.session_key(allowed,m['alerts'].get('history_'+who))
        previous=self._previous(db,t)
        continuing=bool(previous and previous['state']=='done' and previous['native']
                      and previous['profile']==t['profile'] and previous['codex_history']==key
                      and previous['codex_memory']==codex
                      and previous['gemini_memory']==gemini and previous['upto']<=t['upto'])
        # A paused turn includes its addressed messages on recovery. Never queue them twice.
        db.execute("UPDATE turn_mentions SET delivery='merged' WHERE turn=? AND delivery IN ('pending','waiting','steer')",(t['id'],))
        data=self._context(db,m,t,task,previous if continuing else None)
        start=now()
        db.execute("UPDATE turns SET state='running',upto=?,updated=?,stage='',error='' WHERE id=?",(t['upto'],start,t['id']))
        attempt=db.execute("""INSERT INTO attempts(turn,profile,queued,started,pure_mode,codex_memory,gemini_memory,codex_history)
                    VALUES(?,?,?,?,1,?,?,?)""",(t['id'],t['profile'],t['updated'],start,codex,gemini,key)).lastrowid
        db.execute('INSERT OR IGNORE INTO workspaces VALUES (?,?,?,?)',(rid,who,scope,secrets.token_hex(16)))
        folder=db.execute('SELECT folder FROM workspaces WHERE room=? AND role=? AND scope=?',(rid,who,scope)).fetchone()[0]
        self.store.touch(db,rid,False)
        return dict(t,seminar=True,kind=task['kind'],profile=json.loads(t['profile']),context=data,
                    names=labels(m['config']),api_base=m['config'].get('agents',{}).get('custom',{}).get('url','') if member['provider']=='custom' else '',
                    attempt=attempt,started=start,folder=folder,previous=previous,continuing=continuing,
                    codex_memory=codex,gemini_memory=gemini,history=allowed,history_key=key,
                    codex_history=history_scope(allowed.get('codex','off')),pure_mode=True,
                    search=member['search'],commands=commands,peer_enabled=False)

    def pending(self,db,job):
        if job['question'] is not None or job['role']=='scribe':
            return []
        rows=db.execute("""SELECT x.message FROM turn_mentions x JOIN attempts a ON a.turn=x.turn
            WHERE x.turn=? AND a.id=? AND a.ended IS NULL AND x.delivery='pending' ORDER BY x.message""",
            (job['id'],job['attempt'])).fetchall()
        rid=job['room']
        items=[dict(present(db,rid,r[0]),id=r[0]) for r in rows]
        if items and job['role']=='chair':
            m=current(db,rid)
            after=db.execute('SELECT through_note FROM seminar_tasks WHERE turn=?',(job['id'],)).fetchone()[0]
            items[0].update(minutes=compact_notes(db,rid,after),recorded=m['recorded'],schedule=m['schedule'],
                            clock=stamp(),quotas=self._quota(m))
        return items

    @staticmethod
    def accept(db,job,messages):
        if job['role']=='chair' and messages:
            db.execute('UPDATE seminar_tasks SET through_note=max(through_note,?) WHERE turn=?',
                       (messages[0].get('recorded',0),job['id']))

    def before_prompt(self,db,job):
        if not db.execute('SELECT 1 FROM attempts WHERE id=? AND ended IS NULL',(job['attempt'],)).fetchone():
            raise DeskError('任务已停止。')
        if job['profile']['provider']!='codex':
            # A message received while the CLI was connecting can join its first prompt.
            # Once generation starts there is no reliable live steer acknowledgement.
            db.execute("UPDATE turn_mentions SET delivery='pending' WHERE turn=? AND delivery='waiting'",(job['id'],))
        items=self.pending(db,job)
        data=dict(job['context'])
        if items:
            db.execute("UPDATE turn_mentions SET delivery='merged' WHERE turn=? AND delivery='pending'",(job['id'],))
            self.store.touch(db,job['room'],False)
            data['public']=list(data['public'])
            for item in items:
                post={k:v for k,v in item.items() if k not in ('minutes','recorded','schedule','id','clock','quotas')}
                data['public'].append(dict(post,addressed=True))
        if job['role']=='chair' and job['question'] is None:
            m=current(db,job['room'])
            data.update(minutes=compact_notes(db,m['room'],m['heard'] if job['continuing'] else 0),
                        recorded=m['recorded'],schedule=m['schedule'],clock=stamp(),quotas=self._quota(m))
            db.execute('UPDATE seminar_tasks SET through_note=? WHERE turn=?',(m['recorded'],job['id']))
        return dict(job,context=data)

    def _quota(self,m):
        result={}
        for member in m['config']['people'].values():
            provider=member['provider']
            stat=self.balances.get(provider,{})
            if not stat.get('error') and now()-stat.get('at',0)<180000:
                result[provider]=[w for w in stat.get('windows',[]) if not w.get('reset') or w['reset']>now()]
        return result

    def live_providers(self):
        with self.store.db() as db:
            return {person['provider'] for (cfg,) in db.execute("SELECT config FROM seminars WHERE state='live'")
                    for person in json.loads(cfg)['people'].values()}

    def stats_providers(self,rid):
        with self.store.db() as db:
            m=current(db,rid)
            cfg=m['config'] if m['started'] else m['proposed'] or m['config']
            return {person['provider'] for person in cfg['people'].values()}

    def tick(self,balances):
        """Soft constraints become public reminders. No deadline silently ends research."""
        self.balances=balances
        changed=[]
        with self.store.db(True) as db:
            for (rid,) in db.execute("SELECT room FROM seminars WHERE state='live'").fetchall():
                m=current(db,rid)
                plan,alerts=m['plan'],m['alerts']
                elapsed=(now()-m['started'])//60000
                minimum,maximum=plan['min_minutes'],plan['max_minutes']
                warnings={}
                if minimum and elapsed>=minimum:
                    warnings['min'+str(minimum)]=f'已达到 {minimum} 分钟的最低时长目标。'
                if maximum and elapsed>=maximum:
                    warnings['max'+str(maximum)]=f'已到 {maximum} 分钟的用时目标，请说明收尾或延长的判断。'
                elif maximum and elapsed>=maximum-min(30,maximum//5):
                    warnings['soon'+str(maximum)]=f'距目标时间约 {maximum-elapsed} 分钟。'
                quota=self._quota(m)
                for key,levels in plan['quota'].items():
                    provider,period=key.split(':')
                    windows=[w for w in quota.get(provider,()) if period in ('any',str(w['minutes']))]
                    if windows:
                        left=min(w['remaining'] for w in windows)
                        for threshold in levels if isinstance(levels,list) else [levels]:
                            if left<=threshold:
                                warnings[f'{key}-{threshold}']=f'{provider} 剩余额度 {left:g}%，已到 {threshold:g}% 提醒线。'
                    elif elapsed>=1:
                        warnings['unknown'+key]=f'{provider} 暂时无法确认剩余额度。'
                for t in db.execute("""SELECT id,role FROM turns WHERE room=? AND question IS NULL AND role!='scribe'
                                    AND state IN ('queued','running') AND updated<?""",(rid,now()-15*60000)):
                    warnings['idle'+str(t['id'])]=labels(m['config'])[t['role']]+' 已有 15 分钟没有进展，请核对任务状态。'
                if (not m['proposed'] and not alerts.get('stalled') and now()-get_room(db,rid)['updated']>15*60000
                        and not any(self._active(db,rid,w) for w in SPEAKERS)):
                    warnings['stalled']='会议已有 15 分钟没有新任务，请核对未决问题或给出收尾安排。'
                new={k:v for k,v in warnings.items() if k not in alerts}
                if new:
                    alerts.update(dict.fromkeys(new,now()))
                    self.post(db,m,'system','@主持人　'+''.join(new.values()))
                    self.save(db,m)
                    changed.append(rid)
        return changed
