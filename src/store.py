"""Trio · private, transactional, local-only discussion store. No client files are read."""
import base64
import contextlib
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import time

if os.name == 'nt':
    import windows_runtime
    DEFAULT_DIR = windows_runtime.data_dir()
else:
    DEFAULT_DIR = Path.home() / 'Library' / 'Application Support' / 'Tongzhuo'
LABELS = {'codex': 'Codex', 'gemini': 'Gemini', 'me': '你', 'both': '双方'}
PEER = {'codex': 'gemini', 'gemini': 'codex'}
PEER_MODES = ('auto','mention','off')
PEER_LIMIT = 12  # Default. Zero explicitly opts out of the per-question cap.
MAX_BODY = 16000
MAX_TITLE = 56
QUOTA = 6
DIRECT_MS = 10*60*1000
UNLIMITED = 2**50
MENTION = re.compile(r'(?<![a-zA-Z0-9_@.])[@＠](all|codex|gpt|gemini)(?![a-zA-Z0-9_])', re.I|re.ASCII)
SESSION_ID = re.compile(r'[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}')

def provider(job):
    # The two original role keys remain stable seat IDs in existing data.
    return job.get('profile',{}).get('provider',job.get('role'))

def twin_provider(profiles):
    if profiles:
        providers={profiles[w].get('provider',w) for w in PEER}
        if len(providers)==1:
            return providers.pop()
    return None

SEAT={'codex':'a','gemini':'b'}
DUAL_MENTION=re.compile(MENTION.pattern.replace('all|','a|b|all|'),MENTION.flags)

def history_scope(value):
    """A canonical grant also defines which native Codex session is safe to reuse."""
    if value in ('off','all'):
        return value
    if (not isinstance(value,list) or not 1<=len(value)<=500 or
            any(not isinstance(k,str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,100}',k) for k in value)):
        raise DeskError('请选择允许 Codex 查阅的项目，或关闭项目历史。')
    return json.dumps(sorted(set(value)),separators=(',',':'))

def history_value(raw):
    if raw in (None,'off','all'):
        return raw
    try:
        value=json.loads(raw)
        if isinstance(value,list) and history_scope(value)==raw:
            return value
    except (ValueError,TypeError):
        pass
    raise DeskError('请重新设置 Codex 项目历史范围。')

def recipient(body,default='both',twin=None):
    # Ignore quoted replies, e-mail addresses, inline snippets and code fences.
    text=re.sub(r'```[\s\S]*?(?:```|\Z)|`[^`\n]*`', '', body)
    names = {v.lower() for v in (DUAL_MENTION if twin else MENTION).findall(re.sub(r'(?m)^[ \t]*>.*$', '', text))}
    if not names:
        return default
    if 'gpt' in names:
        names.discard('gpt')
        names.add('codex')
    if twin:
        if 'all' in names or twin in names or {'a','b'}<=names:
            return 'both'
        return next((w for w,key in SEAT.items() if key in names),default)
    return names.pop() if len(names)==1 and 'all' not in names else 'both'

# Best-effort prompts for review. Do not send content to a validation service.
LIKELY_KEY=re.compile(r'-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----|\b(?:sk-|ghp_|github_pat_|AIza|xox[baprs]-)[A-Za-z0-9_-]{14,}|\bBearer\s+[A-Za-z0-9._~+/=-]{12,}|\b(?:[\w]*?(?:API_KEY|PASSWORD|SECRET|TOKEN))\s*[:=]\s*["\x27]?[^\s"\x27]{8,}',re.I)

def flagged(text):
    return bool(LIKELY_KEY.search(text))

class DeskError(Exception):
    pass

def now():
    return int(time.time() * 1000)

def private_dir(path):
    path = Path(path)
    if os.name == 'nt':
        windows_runtime.check_path(path)
        path.mkdir(exist_ok=True, parents=True)
        windows_runtime.check_path(path)
        return path
    if path.is_symlink():
        raise DeskError('数据目录不能使用符号链接。')
    path.mkdir(mode=0o700, exist_ok=True, parents=True)
    if path.stat().st_uid != os.getuid():
        raise DeskError('数据目录不属于当前用户。')
    if path.stat().st_mode & 0o077:
        path.chmod(0o700)
    return path

def clean(text, maximum, name='消息'):
    if not isinstance(text, str) or not text.strip():
        raise DeskError(name + '不能为空。')
    if maximum is not None and len(text) > maximum:
        raise DeskError('%s限 %s 个字符。' % (name, maximum))
    if '\x00' in text or any(0xd800 <= ord(c) <= 0xdfff for c in text):
        raise DeskError('文本里有无法显示的字符。')
    return text

def check_dialogue_option(key,value):
    if key=='peer_limit':
        if type(value) is not int or not 0<=value<=99999:
            raise DeskError('请输入 1 至 99,999 的整数，或选择不限次数。')
    elif key=='quota_stops':
        keys={role+':'+period for role in PEER for period in ('any','300','1440','10080')}
        if not isinstance(value,dict) or any(k not in keys or type(v) not in (int,float) or
                                              not 0<=v<=100 for k,v in value.items()):
            raise DeskError('请选择额度窗口，剩余额度应在 0% 至 100% 之间。')
    elif type(value) is not bool:
        raise DeskError('请选择开启或关闭纯净模式。')

def title_str(s):
    return ' '.join(clean(s, MAX_TITLE, '讨论名称').split())

def code():
    # 80 random bits, shared with the selected host only by explicit invitation.
    return base64.b32encode(secrets.token_bytes(10)).decode().rstrip('=')

def normalize(value):
    if not isinstance(value, str):
        raise DeskError('请使用 Trio 页面复制的讨论码。')
    return value.replace('-', '').replace(' ', '').strip().upper()

def pretty(value):
    return '-'.join(value[n:n+4] for n in range(0,len(value),4))

def get_room(db, key):
    row = db.execute('SELECT * FROM rooms WHERE id=?', (normalize(key),)).fetchone()
    if not row:
        raise DeskError('未找到这个讨论。请核对讨论码，或从 Trio 复制邀请。')
    return row

def check_open(row):
    if row['paused']:
        raise DeskError('讨论已暂停。用户恢复前，暂停收发和加入。')

class Store:
    def __init__(self, root=DEFAULT_DIR, registered=False):
        self.root = private_dir(root)
        self.registered = registered
        self.progress_versions = {}
        self.path = self.root / 'discussions.sqlite3'
        if os.name == 'nt':
            for suffix in ('', '-wal', '-shm', '-journal'):
                try:
                    windows_runtime.regular(self.path.with_name(self.path.name+suffix))
                except FileNotFoundError:
                    pass
        if self.path.is_symlink():
            raise DeskError('无法使用链接文件作为讨论库。')
        with self.db(True) as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS rooms (
              id TEXT PRIMARY KEY, title TEXT NOT NULL, created INTEGER NOT NULL,
              updated INTEGER NOT NULL, paused INTEGER NOT NULL DEFAULT 0,
              free_posts INTEGER NOT NULL DEFAULT 0, free_until INTEGER NOT NULL DEFAULT 0,
              version INTEGER NOT NULL DEFAULT 1,
              pinned INTEGER NOT NULL DEFAULT 0, seq INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS participants (
              room TEXT NOT NULL REFERENCES rooms ON DELETE CASCADE,
              role TEXT NOT NULL, joined INTEGER NOT NULL, seen INTEGER NOT NULL DEFAULT 0,
              touched INTEGER NOT NULL DEFAULT 0, listening INTEGER NOT NULL DEFAULT 0,
              PRIMARY KEY(room, role)
            );
            CREATE TABLE IF NOT EXISTS messages (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              room TEXT NOT NULL REFERENCES rooms ON DELETE CASCADE, sender TEXT NOT NULL,
              target TEXT NOT NULL, body TEXT NOT NULL, created INTEGER NOT NULL,
              status TEXT NOT NULL, seq INTEGER, released INTEGER, nonce TEXT,
              edited INTEGER NOT NULL DEFAULT 0,
              UNIQUE(room, sender, nonce), UNIQUE(room, seq)
            );
            CREATE INDEX IF NOT EXISTS messages_order ON messages(room, id);
            CREATE TABLE IF NOT EXISTS ui_focus (
              id INTEGER PRIMARY KEY CHECK(id=1), room TEXT NOT NULL REFERENCES rooms ON DELETE CASCADE,
              expiry INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS preferences (
              id INTEGER PRIMARY KEY CHECK(id=1), future INTEGER NOT NULL DEFAULT 0
            );
            INSERT OR IGNORE INTO preferences(id) VALUES(1);
            CREATE TABLE IF NOT EXISTS seats (
              room TEXT PRIMARY KEY REFERENCES rooms ON DELETE CASCADE,
              profiles TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS turns (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              room TEXT NOT NULL REFERENCES rooms ON DELETE CASCADE,
              role TEXT NOT NULL, profile TEXT NOT NULL, upto INTEGER NOT NULL,
              origin INTEGER REFERENCES messages ON DELETE CASCADE,
              question TEXT, reference INTEGER REFERENCES messages ON DELETE CASCADE,
              reply TEXT, answer INTEGER REFERENCES messages ON DELETE CASCADE,
              state TEXT NOT NULL DEFAULT 'queued', stage TEXT NOT NULL DEFAULT '',
              summary TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '',
              created INTEGER NOT NULL, updated INTEGER NOT NULL, grant_epoch INTEGER,
              UNIQUE(room,origin,role), CHECK((origin IS NULL) != (question IS NULL))
            );
            CREATE INDEX IF NOT EXISTS turns_pending ON turns(role,state,id);
            CREATE TABLE IF NOT EXISTS attempts (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              turn INTEGER NOT NULL REFERENCES turns ON DELETE CASCADE,
              profile TEXT NOT NULL, queued INTEGER NOT NULL, started INTEGER NOT NULL,
              ended INTEGER, state TEXT NOT NULL DEFAULT 'running',
              metrics TEXT NOT NULL DEFAULT '{}', delta TEXT NOT NULL DEFAULT '[]'
            );
            CREATE INDEX IF NOT EXISTS turns_answer ON turns(answer);
            CREATE INDEX IF NOT EXISTS attempts_turn ON attempts(turn,id);
            CREATE TABLE IF NOT EXISTS turn_mentions (
              turn INTEGER NOT NULL REFERENCES turns ON DELETE CASCADE,
              message INTEGER NOT NULL REFERENCES messages ON DELETE CASCADE,
              delivery TEXT NOT NULL DEFAULT 'pending', PRIMARY KEY(turn,message)
            );
            CREATE INDEX IF NOT EXISTS mentions_message ON turn_mentions(message);
            CREATE TABLE IF NOT EXISTS session_history (
              attempt INTEGER PRIMARY KEY REFERENCES attempts ON DELETE CASCADE,
              native TEXT NOT NULL, totals TEXT NOT NULL DEFAULT '{}'
            );
            CREATE TABLE IF NOT EXISTS workspaces (
              room TEXT NOT NULL REFERENCES rooms ON DELETE CASCADE, role TEXT NOT NULL,
              scope TEXT NOT NULL, folder TEXT NOT NULL UNIQUE, PRIMARY KEY(room,role,scope)
            );
            CREATE TRIGGER IF NOT EXISTS close_attempt AFTER UPDATE OF state ON turns
              WHEN OLD.state='running' AND NEW.state!='running'
              BEGIN
                UPDATE attempts SET ended=NEW.updated,state=NEW.state
                       WHERE turn=NEW.id AND ended IS NULL;
              END;
            """)
            db.execute('BEGIN IMMEDIATE')
            if 'recipient' not in {x[1] for x in db.execute('PRAGMA table_info(preferences)')}:
                db.execute("""ALTER TABLE preferences ADD COLUMN recipient TEXT NOT NULL DEFAULT 'both'
                              CHECK(recipient IN ('both','codex','gemini'))""")
            prefs={x[1] for x in db.execute('PRAGMA table_info(preferences)')}
            for col,definition in [('profiles','TEXT'),('theme',"TEXT NOT NULL DEFAULT 'system'"),
                                   ('search','INTEGER NOT NULL DEFAULT 1'),('commands','INTEGER NOT NULL DEFAULT 1'),
                                   ('peer_mode',"TEXT NOT NULL DEFAULT 'auto'"),('codex_memory','INTEGER NOT NULL DEFAULT 0'),
                                   ('gemini_memory','INTEGER NOT NULL DEFAULT 0'),('pure_mode','INTEGER NOT NULL DEFAULT 1'),
                                   ('peer_limit',f'INTEGER NOT NULL DEFAULT {PEER_LIMIT}'),
                                   ('quota_stops',"TEXT NOT NULL DEFAULT '{}'"),
                                   ('codex_history',"TEXT NOT NULL DEFAULT 'off'")]:
                if col not in prefs:
                    db.execute('ALTER TABLE preferences ADD COLUMN '+col+' '+definition)
            if 'profiles' not in prefs:
                # Import the previous new-room defaults once. Subsequent edits are local.
                db.execute("""UPDATE preferences SET profiles=(SELECT s.profiles FROM seats s
                              JOIN rooms r ON s.room=r.id ORDER BY r.pinned DESC,r.updated DESC,r.rowid DESC LIMIT 1)""")
            if 'edited' not in {x[1] for x in db.execute('PRAGMA table_info(messages)')}:
                db.execute('ALTER TABLE messages ADD COLUMN edited INTEGER NOT NULL DEFAULT 0')
            if 'free_until' not in {x[1] for x in db.execute('PRAGMA table_info(rooms)')}:
                db.execute('ALTER TABLE rooms ADD COLUMN free_until INTEGER NOT NULL DEFAULT 0')
            columns={x[1] for x in db.execute('PRAGMA table_info(rooms)')}
            for col,definition in [('policy',"TEXT NOT NULL DEFAULT 'legacy'"),('rounds','INTEGER NOT NULL DEFAULT 0'),
                                   ('epoch','INTEGER NOT NULL DEFAULT 0'),('archived','INTEGER NOT NULL DEFAULT 0'),
                                   ('search','INTEGER'),('commands','INTEGER'),('peer_mode','TEXT'),('codex_memory','INTEGER'),
                                   ('gemini_memory','INTEGER'),('peer_count','INTEGER NOT NULL DEFAULT 0'),
                                   ('pure_mode','INTEGER'),('peer_limit','INTEGER'),('quota_stops','TEXT'),
                                   ('codex_history','TEXT'),('seat_recipient','TEXT')]:
                if col not in columns:
                    db.execute('ALTER TABLE rooms ADD COLUMN '+col+' '+definition)
            if 'peer' not in {x[1] for x in db.execute('PRAGMA table_info(turns)')}:
                db.execute("ALTER TABLE turns ADD COLUMN peer TEXT NOT NULL DEFAULT ''")
            attempts={x[1] for x in db.execute('PRAGMA table_info(attempts)')}
            for col in ('codex_memory','gemini_memory','pure_mode'):
                if col not in attempts:
                    db.execute('ALTER TABLE attempts ADD COLUMN '+col+' INTEGER NOT NULL DEFAULT 0')
            if 'codex_history' not in attempts:
                db.execute("ALTER TABLE attempts ADD COLUMN codex_history TEXT NOT NULL DEFAULT 'off'")
                if 'app_ref' in {x[1] for x in db.execute('PRAGMA table_info(turns)')}:
                    # Never resume a pre-upgrade native session that received a manual
                    # excerpt, including a later turn in the same Gemini conversation.
                    db.execute("""UPDATE attempts SET codex_history='legacy' WHERE id IN (
                        SELECT attempt FROM session_history WHERE native IN (
                            SELECT h.native FROM session_history h JOIN attempts a ON h.attempt=a.id
                            JOIN turns t ON t.id=a.turn WHERE t.app_ref IS NOT NULL))""")
            db.execute("CREATE INDEX IF NOT EXISTS turns_room_state ON turns(room,state,peer)")
            from research import Workshop
            self.research=Workshop(self,db)
            from seminar import Seminar
            self.seminar=Seminar(self,db)
        if os.name != 'nt':
            self.path.chmod(0o600)

    @contextlib.contextmanager
    def db(self, write=False):
        if self.registered and not (self.root/'installed.json').is_file():
            raise DeskError('Trio 的客户端接入已经回退，工具暂不可用。')
        db = sqlite3.connect(str(self.path), timeout=7, isolation_level=None)
        try:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA busy_timeout=7000')
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('PRAGMA secure_delete=ON')
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def focus(self, rid, *, restarting=False):
        # The OS launcher sees only the app path, never a message or discussion code.
        with self.db(True) as db:
            if restarting:
                # Include hidden, archived and private turns, even after a policy change.
                if db.execute("SELECT 1 FROM turns WHERE state IN ('queued','running') LIMIT 1").fetchone():
                    raise DeskError('仍有回复正在生成或排队。请等回复完成后再更新。')
                if not rid:
                    return
            r=get_room(db,rid)
            db.execute('INSERT OR REPLACE INTO ui_focus VALUES(1,?,?)',(r['id'],now()+120000))

    def take_focus(self):
        with self.db() as db:
            if not db.execute('SELECT 1 FROM ui_focus').fetchone():
                return ''
        with self.db(True) as db:
            row=db.execute('SELECT room FROM ui_focus WHERE expiry>?',(now(),)).fetchone()
            db.execute('DELETE FROM ui_focus')
            return row[0] if row else ''

    def touch(self, db, rid, activity=True):
        if activity:
            db.execute('UPDATE rooms SET updated=?, version=version+1 WHERE id=?',(now(),rid))
        else:
            db.execute('UPDATE rooms SET version=version+1 WHERE id=?',(rid,))

    def _join(self, db, rid, role):
        t = now()
        n = db.execute('INSERT OR IGNORE INTO participants(room,role,joined,touched) VALUES (?,?,?,?)',
                       (rid,role,t,t)).rowcount
        if n:
            self.touch(db,rid,False)
        return bool(n)

    def _set_recipient(self,db,who,rid=None):
        if who not in ('both','codex','gemini'):
            raise DeskError('请选择 GPT、Gemini 或双方。')
        if rid:
            db.execute('UPDATE rooms SET seat_recipient=? WHERE id=?',(who,rid))
            self.touch(db,rid,False)
        else:
            db.execute('UPDATE preferences SET recipient=? WHERE id=1',(who,))

    def set_recipient(self,who,rid=None):
        with self.db(True) as db:
            if rid:
                rid=get_room(db,rid)['id']
                if not twin_provider(self._profiles(db,rid)):
                    raise DeskError('请在设置中更改默认对象。')
            self._set_recipient(db,who,rid)

    def set_preferences(self,p,profiles):
        future=p.get('future')
        for key in ('pure_mode','peer_limit','quota_stops'):
            if key in p:
                check_dialogue_option(key,p[key])
        if (type(future) is not int or not -1<=future<=99999 or
                any(type(p.get(k)) is not bool for k in ('search','commands')) or
                any(k in p and type(p[k]) is not bool for k in ('codex_memory','gemini_memory')) or
                p.get('theme') not in ('system','light','dark')):
            raise DeskError('请检查设置和讨论数量。')
        with self.db(True) as db:
            self._set_recipient(db,p.get('recipient'))
            if 'peer_mode' in p:
                mode=p['peer_mode']
                if mode not in PEER_MODES:
                    raise DeskError('请选择自动接话方式。')
                if mode!=db.execute('SELECT peer_mode FROM preferences WHERE id=1').fetchone()[0]:
                    db.execute('UPDATE preferences SET peer_mode=? WHERE id=1',(mode,))
                    for r in db.execute("SELECT id FROM rooms WHERE peer_mode IS NULL").fetchall():
                        self._cancel_peers(db,r['id'],ordinary=True)
                        self.touch(db,r['id'],False)
            db.execute('''UPDATE preferences SET profiles=?,future=?,search=?,commands=?,theme=?,
                          pure_mode=coalesce(?,pure_mode),peer_limit=coalesce(?,peer_limit),
                          quota_stops=coalesce(?,quota_stops),
                          codex_memory=coalesce(?,codex_memory),gemini_memory=coalesce(?,gemini_memory),
                          codex_history=coalesce(?,codex_history) WHERE id=1''',
                       (json.dumps(profiles),future,p['search'],p['commands'],p['theme'],
                        p.get('pure_mode'),p.get('peer_limit'),
                        json.dumps(p['quota_stops']) if 'quota_stops' in p else None,
                        p.get('codex_memory'),p.get('gemini_memory'),
                        history_scope(p['codex_history']) if 'codex_history' in p else None))

    def set_theme(self,theme):
        if theme not in ('system','light','dark'):
            raise DeskError('外观选项无效。')
        with self.db(True) as db:
            db.execute('UPDATE preferences SET theme=? WHERE id=1',(theme,))

    @staticmethod
    def _route(db,rid,body):
        default=db.execute('''SELECT coalesce(r.seat_recipient,p.recipient) FROM preferences p JOIN rooms r
                              ON r.id=? WHERE p.id=1''',(rid,)).fetchone()
        if not default:
            raise DeskError('讨论不存在。')
        default=default[0]
        return recipient(body,default,twin_provider(Store._profiles(db,rid)))

    def create(self, title, actor='me', body=None, target='both', nonce=None, profiles=None, policy=None,
               default_recipient=None,peer_mode=None,codex_memory=None,gemini_memory=None,
               pure_mode=None,peer_limit=None,quota_stops=None,codex_history=None):
        for key,value in (('pure_mode',pure_mode),('peer_limit',peer_limit),('quota_stops',quota_stops)):
            if value is not None:
                check_dialogue_option(key,value)
        if peer_mode is not None and peer_mode not in PEER_MODES:
            raise DeskError('请选择自动接话方式。')
        if any(v is not None and type(v) is not bool for v in (codex_memory,gemini_memory)):
            raise DeskError('请选择跨会话记忆的使用方式。')
        rid, t = code(), now()
        with self.db(True) as db:
            db.execute('''INSERT INTO rooms (id,title,created,updated,peer_mode,codex_memory,gemini_memory,pure_mode,
                          peer_limit,quota_stops,codex_history) VALUES (?,?,?,?,?,?,?,?,?,?,?)''',
                       (rid,title_str(title),t,t,peer_mode,codex_memory,gemini_memory,pure_mode,peer_limit,
                        json.dumps(quota_stops) if quota_stops is not None else None,
                        history_scope(codex_history) if codex_history is not None else None))
            if actor in PEER:
                self._join(db,rid,actor)
            if profiles:
                self._configure(db,rid,profiles)
                if twin_provider(profiles):
                    self._set_recipient(db,default_recipient or 'both',rid)
                elif default_recipient is not None:
                    self._set_recipient(db,default_recipient)
                if body and actor=='me':
                    target=self._route(db,rid,body)
            if policy is None or policy=={'mode':'default'}:
                future=db.execute('SELECT future FROM preferences').fetchone()[0]
                if future:
                    self._policy(db,rid,{'mode':'room'})
                    db.execute("UPDATE rooms SET policy='inherited' WHERE id=?",(rid,))
                    if future>0:
                        db.execute('UPDATE preferences SET future=future-1')
            else:
                self._policy(db,rid,policy)
            post = self._post(db,rid,actor,target,body,nonce) if body is not None else None
            if post and profiles and actor=='me':
                self._queue(db,rid,post)
        return rid, post

    def _configure(self,db,rid,profiles):
        check_open(get_room(db,rid))
        if self.seminar.exists(db,rid):
            raise DeskError('请在研讨模式管理本场。')
        current=self._profiles(db,rid)
        if twin_provider(current)!=twin_provider(profiles) and (current or db.execute(
                'SELECT 1 FROM participants WHERE room=?',(rid,)).fetchone()):
            raise DeskError('已有讨论不能更换参与者组合，请新建讨论。')
        db.execute('INSERT OR REPLACE INTO seats VALUES(?,?)',(rid,json.dumps(profiles,ensure_ascii=False)))
        for who in PEER:
            self._join(db,rid,who)
        self.touch(db,rid,False)

    def configure(self,rid,profiles):
        with self.db(True) as db:
            self._configure(db,normalize(rid),profiles)

    @staticmethod
    def _policy(db,rid,value):
        if not isinstance(value,dict):
            raise DeskError('请选择确认方式。')
        mode,n=value.get('mode'),value.get('amount')
        if mode not in ('review','minutes','posts','rounds','room','rooms','always'):
            raise DeskError('请选择确认方式。')
        if mode in ('minutes','posts','rounds','rooms'):
            max_n=5256000 if mode=='minutes' else 99999
            if type(n) is not int or not 1<=n<=max_n:
                raise DeskError('请输入 1 到 %s 之间的整数。'%max_n)
        if mode in ('rooms','always'):
            db.execute('UPDATE preferences SET future=?',(n-1 if mode=='rooms' else -1,))
            mode='inherited'
        direct=mode not in ('review','rounds')
        posts=n if mode=='posts' else UNLIMITED if direct else 0
        until=now()+n*60000 if mode=='minutes' else UNLIMITED if direct else 0
        db.execute('UPDATE rooms SET policy=?,rounds=?,free_posts=?,free_until=?,epoch=epoch+1 WHERE id=?',
                   (mode,n if mode=='rounds' else 0,posts,until,rid))

    def restore_defaults(self):
        with self.db(True) as db:
            db.execute('UPDATE preferences SET future=0')
            db.execute("""UPDATE rooms SET policy='review',free_posts=0,free_until=0,
                          epoch=epoch+1,version=version+1 WHERE policy='inherited'""")

    def join(self, rid, role):
        with self.db(True) as db:
            row=get_room(db,rid)
            check_open(row)
            self._require_relay(db,row['id'])
            return self._join(db,row['id'],role)

    @staticmethod
    def _require_relay(db,rid):
        if db.execute('SELECT 1 FROM seminars WHERE room=?',(rid,)).fetchone():
            raise DeskError('研讨仅能在 Trio 内参与。')
        if twin_provider(Store._profiles(db,rid)):
            raise DeskError('同类双助手讨论只能在 Trio 内参与。')

    @staticmethod
    def _member(db, rid, role):
        p=db.execute('SELECT * FROM participants WHERE room=? AND role=?',(rid,role)).fetchone()
        if not p:
            raise DeskError('请先用用户分享的讨论码执行 join。')
        return p

    def _post(self,db,rid,sender,target,body,nonce=None,grant=None,pure_output=False,study_epoch=None):
        r=get_room(db,rid)
        check_open(r)
        clean(body, None if pure_output else MAX_BODY)
        if sender not in ('codex','gemini','me') or target not in ('codex','gemini','me','both') or sender == target:
            raise DeskError('请检查消息的发送方和接收方。')
        if sender in PEER:
            self._member(db,rid,sender)
        if nonce:
            clean(nonce,96,'消息标识')
            old = db.execute('SELECT * FROM messages WHERE room=? AND sender=? AND nonce=?',
                             (rid,sender,nonce)).fetchone()
            if old:
                if old['body'] != body or old['target']!=target:
                    raise DeskError('这个消息标识已用于另一条消息。')
                return dict(old)
        else:
            nonce=None
        t = now()
        granted = (r['policy']=='rounds' and grant==r['epoch']) or study_epoch==r['epoch']
        pending = sender!='me' and (flagged(body) or not (granted or (r['free_posts']>0 and r['free_until']>t)))
        seq=None if pending else r['seq']+1
        if pending:
            n=db.execute("SELECT count(*) FROM messages WHERE room=? AND status='pending'", (rid,)).fetchone()[0]
            if n>=16:
                raise DeskError('还有 16 条待确认消息，请用户先处理。')
        else:
            db.execute('UPDATE rooms SET seq=?, free_posts=free_posts-? WHERE id=?',
                       (seq,int(sender!='me' and not granted),rid))
        mid=db.execute("""INSERT INTO messages(room,sender,target,body,created,status,seq,released,nonce)
                        VALUES(?,?,?,?,?,?,?,?,?)""",(rid,sender,target,body,t,'pending' if pending else 'sent',
                                                     seq,None if pending else t,nonce)).lastrowid
        self.touch(db,rid)
        return dict(db.execute('SELECT * FROM messages WHERE id=?',(mid,)).fetchone())

    def send(self,rid,sender,body,target,nonce=None,trigger=False):
        with self.db(True) as db:
            rid=normalize(rid)
            if sender in PEER or self.seminar.exists(db,rid):
                self._require_relay(db,rid)
            if trigger and sender=='me':
                target=self._route(db,rid,body)
            post=self._post(db,rid,sender,target,body,nonce)
            if sender=='me' and trigger:
                self._queue(db,rid,post)
            return post

    def control(self,rid,op,value=None,mid=None):
        with self.db(True) as db:
            r=get_room(db,rid)
            rid=r['id']
            meeting=self.seminar.exists(db,rid)
            if meeting and op not in ('archive','pin','rename','delete'):
                raise DeskError('请在研讨模式调整本场。')
            if op=='policy':
                check_open(r)
                self._policy(db,rid,value)
            elif op=='archive':
                if type(value) is not bool:
                    raise DeskError('请选择归档或恢复。')
                db.execute('UPDATE rooms SET archived=? WHERE id=?',(value,rid))
                if value:
                    if meeting:
                        self.seminar.stop(db,rid)
                    self.research.pause(db,rid,'讨论已归档。')
                    self._cancel_peers(db,rid)
            elif op=='peer_mode':
                if value is not None and value not in PEER_MODES:
                    raise DeskError('请选择自动接话方式。')
                old=self._peer_mode(db,rid)
                db.execute('UPDATE rooms SET peer_mode=? WHERE id=?',(value,rid))
                if self._peer_mode(db,rid)!=old:
                    self._cancel_peers(db,rid,ordinary=True)
            elif op=='stops':
                if value is None:
                    limit=rules=None
                else:
                    if not isinstance(value,dict) or set(value)!={'peer_limit','quota_stops'}:
                        raise DeskError('请检查停止条件。')
                    for k,v in value.items():
                        check_dialogue_option(k,v)
                    limit,rules=value['peer_limit'],json.dumps(value['quota_stops'])
                db.execute('UPDATE rooms SET peer_limit=?,quota_stops=? WHERE id=?',(limit,rules,rid))
            elif op in ('pure_mode','peer_limit'):
                if value is not None:
                    check_dialogue_option(op,value)
                db.execute('UPDATE rooms SET '+op+'=? WHERE id=?',(value,rid))
            elif op in ('codex_memory','gemini_memory'):
                if value is not None and type(value) is not bool:
                    raise DeskError('请选择跨会话记忆的使用方式。')
                db.execute('UPDATE rooms SET '+op+'=? WHERE id=?',(value,rid))
            elif op=='codex_history':
                db.execute('UPDATE rooms SET codex_history=? WHERE id=?',
                           (history_scope(value) if value is not None else None,rid))
            elif op=='permissions':
                if (not isinstance(value,dict) or set(value)!={'search','commands'} or
                        any(value[k] is not None and type(value[k]) is not bool for k in ('search','commands'))):
                    raise DeskError('请选择跟随全局、开启或关闭。')
                db.execute('UPDATE rooms SET search=?,commands=? WHERE id=?',
                           (value['search'],value['commands'],rid))
            elif op in ('pause','pin','allow'):
                if not isinstance(value,bool):
                    raise DeskError('需要明确选择开启或关闭。')
                if op=='allow':
                    check_open(r)
                    db.execute("UPDATE rooms SET policy='legacy',rounds=0,epoch=epoch+1,free_posts=?, free_until=? WHERE id=?",
                               (QUOTA if value else 0, now()+DIRECT_MS if value else 0,rid))
                elif op=='pause':
                    if value:
                        self.research.pause(db,rid,'讨论已暂停，恢复后可继续。')
                    db.execute("UPDATE rooms SET paused=?,policy='review',rounds=0,epoch=epoch+1,free_posts=0, free_until=0 WHERE id=?",(int(value),rid))
                    db.execute('UPDATE participants SET listening=0 WHERE room=?',(rid,))
                    db.execute("UPDATE turns SET state='cancelled',updated=? WHERE room=? AND state IN ('running','queued')",(now(),rid))
                else:
                    db.execute('UPDATE rooms SET pinned=? WHERE id=?',(int(value),rid))
            elif op=='rename':
                db.execute('UPDATE rooms SET title=? WHERE id=?',(title_str(value),rid))
            elif op in ('approve','block'):
                if type(mid) is not int:
                    raise DeskError('缺少待确认消息。')
                m=db.execute('SELECT * FROM messages WHERE id=? AND room=?',(mid,rid)).fetchone()
                if not m or m['status']!='pending':
                    raise DeskError('这条消息已处理，请刷新记录。')
                if op=='approve':
                    check_open(r)
                    # Replace the local draft, keep no unredacted copy in the released row.
                    new=m['body']
                    if value is not None:
                        pure=db.execute("""SELECT 1 FROM turns t JOIN attempts a ON a.turn=t.id
                            WHERE t.answer=? AND a.state='done' AND a.pure_mode=1""",(mid,)).fetchone()
                        new=clean(value,None if pure else MAX_BODY)
                    db.execute("UPDATE messages SET status='sent', released=?, seq=?,body=?,edited=? WHERE id=?",
                               (now(),r['seq']+1,new,int(new!=m['body']),mid))
                    db.execute('UPDATE rooms SET seq=seq+1 WHERE id=?',(rid,))
                    self._queue_peer(db,rid,mid)
                else:
                    db.execute("UPDATE messages SET status='blocked' WHERE id=?",(mid,))
                    if db.execute("SELECT 1 FROM study_steps s JOIN turns t ON s.turn=t.id WHERE t.answer=?",(mid,)).fetchone():
                        self.research.pause(db,rid,'上一条发言已被拦下，继续时会重做这一步。')
            elif op=='delete':
                if value!=r['title']:
                    raise DeskError('名称未匹配，未删除。')
                if meeting and db.execute("""SELECT 1 FROM seminars WHERE room=? AND
                           (state='live' OR EXISTS (SELECT 1 FROM turns WHERE room=? AND state='queued'))""",
                           (rid,rid)).fetchone():
                    raise DeskError('请先停止本场研讨。')
                if db.execute("""SELECT 1 FROM turns WHERE room=? AND state='running'""",(rid,)).fetchone():
                    raise DeskError('请先停止正在运行的回复，再删除讨论和工作文件。')
                folders=[a[0] for a in db.execute('SELECT folder FROM workspaces WHERE room=?',(rid,))]
                twin=twin_provider(self._profiles(db,rid))
                sessions=db.execute("""SELECT DISTINCT t.role,h.native,a.profile FROM session_history h
                    JOIN attempts a ON a.id=h.attempt JOIN turns t ON t.id=a.turn WHERE t.room=?""",(rid,)).fetchall()
                db.execute("UPDATE seminar_preferences SET chat=NULL WHERE chat=?",(rid,))
                db.execute("UPDATE seminar_preferences SET seminar=NULL WHERE seminar=?",(rid,))
                db.execute('DELETE FROM rooms WHERE id=?',(rid,))
                self.progress_versions.pop(rid,None)
                return folders,[(json.loads(p).get('provider',twin or role),sid) for role,sid,p in sessions]
            else:
                raise DeskError('不支持这个操作。')
            self.touch(db,rid,op in ('approve','block'))

    def find_messages(self,query,only_marks=False):
        """Read-only search for the window. Never available to the model or external relay."""
        if type(only_marks) is not bool:
            raise DeskError('请选择有效的搜索范围。')
        query=clean(query,140,'搜索词').strip() if query else ''
        if not query and not only_marks:
            return []
        with self.db() as db:
            results=db.execute("""SELECT m.id,m.room,m.sender,m.seq,m.released,m.body,b.category,b.note
                FROM messages m LEFT JOIN bookmarks b ON b.message=m.id
                WHERE m.status='sent' AND NOT EXISTS (SELECT 1 FROM seminars s WHERE s.room=m.room)
                AND (?=0 OR b.message IS NOT NULL)
                AND (instr(lower(m.body),lower(?)) OR instr(lower(b.note),lower(?))
                     OR instr(b.category,?))
                ORDER BY m.released DESC,m.id DESC LIMIT 51""",(only_marks,query,query,query))
            hits=[]
            for r in results:
                note=r['note'] or ''
                target=note if query and query.lower() in note.lower() else r['body']
                start=max(0,target.lower().find(query.lower())-36)
                snippet=('…' if start else '')+target[start:start+185]+('…' if len(target)>start+185 else '')
                hits.append(dict(id=r['id'],room=r['room'],sender=r['sender'],seq=r['seq'],
                      released=r['released'],category=r['category'],note=target is note and bool(note),snippet=snippet))
            return hits

    def snapshot(self, selected='', known=0, incremental=False):
        with self.db() as db:
            # Only expose current fields. Older databases may retain retired settings.
            rooms=[dict(r) for r in db.execute("""
              SELECT r.id,r.title,r.created,r.updated,r.paused,r.free_posts,r.free_until,r.version,
                r.pinned,r.seq,r.policy,r.rounds,r.epoch,r.seat_recipient,r.archived,r.search,r.commands,r.peer_mode,r.peer_count,
                r.codex_memory,r.gemini_memory,r.pure_mode,r.peer_limit,r.quota_stops,r.codex_history,
                (SELECT state FROM seminars s WHERE s.room=r.id) AS seminar_state,
                (SELECT count(*) FROM messages m WHERE m.room=r.id) AS total,
                (SELECT state FROM studies s WHERE s.room=r.id ORDER BY id DESC LIMIT 1) AS study_state,
                EXISTS(SELECT 1 FROM turns t WHERE t.room=r.id AND t.state IN ('queued','running')) AS working,
                (SELECT state FROM turns t WHERE t.room=r.id AND t.question IS NULL ORDER BY id DESC LIMIT 1) AS last_state,
                EXISTS(SELECT 1 FROM turns t WHERE t.room=r.id AND t.grant_epoch=r.epoch
                       AND t.state IN ('queued','running')) AS finishing_round,
                (SELECT count(*) FROM messages m WHERE m.room=r.id AND m.status='pending') AS pending
              FROM rooms r ORDER BY pinned DESC, updated DESC, rowid DESC
            """)]
            prefs=db.execute('SELECT * FROM preferences WHERE id=1').fetchone()
            data={'rooms':rooms,'now':now(),'future':prefs['future'],'default_recipient':prefs['recipient']}
            data['seminarPreferences']=self.seminar.preferences(db)
            data['defaults']=dict(profiles=json.loads(prefs['profiles']) if prefs['profiles'] else None,
                                  peer_mode=prefs['peer_mode'],peer_limit=prefs['peer_limit'],
                                  quota_stops=json.loads(prefs['quota_stops']),
                                  pure_mode=bool(prefs['pure_mode']),
                                  codex_memory=bool(prefs['codex_memory']),gemini_memory=bool(prefs['gemini_memory']),
                                  codex_history=history_value(prefs['codex_history']),
                                  search=bool(prefs['search']),commands=bool(prefs['commands']),theme=prefs['theme'])
            profiles={x['room']:json.loads(x['profiles']) for x in db.execute('SELECT * FROM seats')}
            for entry in rooms:
                entry['profiles']=profiles.get(entry['id'])
                entry['codex_history']=history_value(entry['codex_history'])
                if entry['quota_stops'] is not None:
                    entry['quota_stops']=json.loads(entry['quota_stops'])
                if entry['free_until']<=data['now']:
                    entry['free_posts']=0
                if not entry['free_posts'] and not entry['rounds'] and not entry['finishing_round']:
                    entry['policy']='review'
            if selected and any(r['id']==selected for r in rooms):
                meta=next(r for r in rooms if r['id']==selected)
                data['members']=[dict(x) for x in db.execute(
                    'SELECT role,joined,seen,touched,listening FROM participants WHERE room=?',(selected,))]
                start,end=self.progress_versions.get(selected,(0,0))
                if (incremental and type(known) is int and 0<start<=known<end==meta['version']):
                    # Only progress events since the last snapshot. Any other write advances
                    # the room version outside this interval and forces the original full read.
                    data['progress']=[dict(t,metrics=json.loads(t['metrics'])) for t in db.execute(
                        """SELECT t.id,t.stage,t.summary,t.updated,a.id AS attempt,a.metrics
                         FROM turns t JOIN attempts a ON t.id=a.turn
                         WHERE t.room=? AND t.state='running' AND a.ended IS NULL""",(selected,))]
                elif meta['version']!=known:
                    if meta['seminar_state']:
                        data['seminar']=self.seminar.view(db,selected)
                    data['studies']=self.research.view(db,selected)
                    data['bookmarks']=self.research.bookmarks(db,selected)
                    data['summaries']=self.research.summaries(db,selected)
                    data['turns']=[dict(x,profile=json.loads(x['profile']),attempts=[]) for x in db.execute(
                        """SELECT id,role,profile,origin,upto,peer,question,reference,reply,answer,state,stage,summary,
                                  error,created,updated FROM turns WHERE room=? ORDER BY id""",(selected,))]
                    by_id={t['id']:t for t in data['turns']}
                    for m in db.execute("""SELECT x.* FROM turn_mentions x JOIN messages m ON m.id=x.message
                                        WHERE m.room=? AND m.status IN ('sent','brief') ORDER BY m.id""",(selected,)):
                        by_id[m['turn']].setdefault('mentions',[]).append(dict(id=m['message'],delivery=m['delivery']))
                    for a in db.execute("""SELECT a.* FROM attempts a JOIN turns t ON t.id=a.turn
                                        WHERE t.room=? ORDER BY a.id""",(selected,)):
                        by_id[a['turn']]['attempts'].append(dict(id=a["id"],profile=json.loads(a["profile"]),
                            started=a["started"],ended=a["ended"],state=a["state"],queued=a["queued"],
                            pure_mode=bool(a["pure_mode"]),metrics=json.loads(a["metrics"])))
                    data['messages']=[dict(x) for x in db.execute(
                       """SELECT id,sender,target,body,created,status,seq,released,edited
                       FROM messages WHERE room=? ORDER BY id""",(selected,))]
                    for m in data['messages']:
                        if m['status']=='pending':
                            m['sensitive']=flagged(m['body'])
            return data

    def receive(self,rid,role,after=None,wait=0):
        """The cursor is release order, not draft insertion order. No draft text leaves the desk."""
        rid=normalize(rid)
        if type(wait) is not int or not 0<=wait<=45:
            raise DeskError('wait_seconds 需为 0 至 45 的整数。')
        if after is not None and (type(after) is not int or after < 0):
            raise DeskError('after 必须是非负整数。')
        with self.db(True) as db:
            room=get_room(db,rid)
            check_open(room)
            self._require_relay(db,rid)
            p=self._member(db,rid,role)
            offset=p['seen'] if after is None else after
            if offset>p['seen']:
                raise DeskError('不能跳过尚未收取的消息。请使用上次返回的 cursor 或省略 after。')
            marker=now()+wait*1000 if wait else 0
            db.execute('UPDATE participants SET listening=?,touched=? WHERE room=? AND role=?',
                       (marker,now(),rid,role))
        until=time.monotonic()+wait
        while time.monotonic()<until:
            with self.db() as db:
                room=get_room(db,rid)
                check_open(room)
                if self._member(db,rid,role)['listening']!=marker:
                    raise DeskError('本次等待已取消。请在需要时重新收取。')
                if room['seq']>offset and db.execute(
                      "SELECT 1 FROM messages WHERE room=? AND seq>? AND sender!=? LIMIT 1",
                      (rid,offset,role)).fetchone():
                    break
            time.sleep(min(.45, max(0,until-time.monotonic())))
        with self.db(True) as db:
            room=get_room(db,rid)
            check_open(room)
            if wait and self._member(db,rid,role)['listening']!=marker:
                raise DeskError('本次等待已取消。请在需要时重新收取。')
            messages=[]
            size=0
            for m in db.execute("""SELECT seq,sender,target,body,released,edited AS edited_by_user FROM messages
                                WHERE room=? AND seq>? AND status='sent' ORDER BY seq LIMIT 40""",
                                (rid,offset)):
                if messages and size+len(m['body'])>26000:
                    break
                messages.append(dict(m))
                size+=len(m['body'])
            seq=messages[-1]['seq'] if messages else offset
            db.execute('UPDATE participants SET seen=max(seen,?), touched=?,listening=0 WHERE room=? AND role=?',
                       (seq,now(),rid,role))
            statuses=[dict(q) for q in db.execute("""SELECT id,status,seq,edited AS edited_by_user FROM messages
                      WHERE room=? AND sender=? ORDER BY id DESC LIMIT 5""",(rid,role))]
            return {'room':pretty(rid),'cursor':seq, 'more':seq<room['seq'],
                    'messages':messages, 'own_recent':statuses,
                    'peer_joined':bool(db.execute('SELECT 1 FROM participants WHERE room=? AND role=?',
                                                (rid,PEER[role])).fetchone())}

    def room_info(self,rid,role):
        with self.db() as db:
            r=get_room(db,rid)
            self._require_relay(db,r['id'])
            self._member(db,r['id'],role)
            return {'room':pretty(r['id']),'paused':bool(r['paused']),
                    'peer_joined':bool(db.execute('SELECT 1 FROM participants WHERE room=? AND role=?',
                                                (r['id'],PEER[role])).fetchone())}


    # Only desktop turns can wake a peer. Original-window MCP tools remain manual.
    @staticmethod
    def _profiles(db,rid):
        row=db.execute('SELECT profiles FROM seats WHERE room=?',(rid,)).fetchone()
        return json.loads(row[0]) if row else None

    @staticmethod
    def _peer_mode(db,rid):
        return db.execute("""SELECT coalesce(r.peer_mode,p.peer_mode) FROM rooms r
                           JOIN preferences p ON p.id=1 WHERE r.id=?""",(rid,)).fetchone()[0]

    @staticmethod
    def _cancel_peers(db,rid,ordinary=False):
        db.execute("""UPDATE turns SET state='cancelled',updated=? WHERE room=?
                      AND peer!='' AND (?=0 OR peer!='study') AND state IN ('queued','running')""",(now(),rid,ordinary))

    def still_running(self,job):
        with self.db() as db:
            if 'preflight' in job:
                return bool(db.execute("SELECT 1 FROM turns WHERE id=? AND state='queued' AND peer!=''",(job['id'],)).fetchone())
            return bool(db.execute("SELECT 1 FROM attempts WHERE id=? AND ended IS NULL",
                                   (job['attempt'],)).fetchone())

    def record_session(self,job,native,totals):
        """Reserve the native turn before it can add an unreleased draft to history."""
        with self.db(True) as db:
            if not db.execute("""SELECT 1 FROM attempts a JOIN turns t ON t.id=a.turn
                                 WHERE a.id=? AND a.turn=? AND t.room=? AND t.role=? AND a.ended IS NULL""",
                              (job['attempt'],job['id'],job['room'],job['role'])).fetchone():
                raise DeskError('这轮请求已停止。')
            other=db.execute("""SELECT 1 FROM session_history h JOIN attempts a ON h.attempt=a.id
                                JOIN turns t ON a.turn=t.id WHERE h.native=? AND
                                (t.room!=? OR t.role!=? OR (t.question IS NOT NULL)!=? OR a.codex_memory!=?
                                 OR a.gemini_memory!=? OR a.codex_history!=?) LIMIT 1""",
                             (native,job['room'],job['role'],job['question'] is not None,job['codex_memory'],
                              job['gemini_memory'],job.get('history_key',job['codex_history']))).fetchone()
            if other:
                raise DeskError('客户端会话已分配给其他参与者或对话，已停止。')
            db.execute("""INSERT INTO session_history VALUES(?,?,?)
                       ON CONFLICT(attempt) DO UPDATE SET totals=excluded.totals""",
                       (job['attempt'],native,json.dumps(totals)))

    def workspace_names(self,rid):
        with self.db() as db:
            return [r[0] for r in db.execute('SELECT folder FROM workspaces WHERE room=?',(rid,))]

    @staticmethod
    def _turn_options(db,rid,who):
        codex,gemini,pure,history=db.execute("""SELECT coalesce(r.codex_memory,p.codex_memory),
            coalesce(r.gemini_memory,p.gemini_memory),coalesce(r.pure_mode,p.pure_mode),
            coalesce(r.codex_history,p.codex_history) FROM rooms r CROSS JOIN preferences p
            WHERE r.id=? AND p.id=1""",(rid,)).fetchone()
        who=twin_provider(Store._profiles(db,rid)) or who
        return who=='codex' and bool(codex),who=='gemini' and bool(gemini),bool(pure),history if who=='codex' else 'off'

    def history_allowed(self,job,source='codex'):
        """A settings change can revoke further lookups even during a running turn."""
        if job.get('seminar'):
            return self.seminar.history_allowed(job,source)
        if source!='codex' or provider(job)!='codex' or job['codex_history']=='off':
            return False
        with self.db() as db:
            return bool(db.execute("""SELECT 1 FROM attempts a JOIN turns t ON a.turn=t.id
                JOIN rooms r ON r.id=t.room JOIN preferences p ON p.id=1
                WHERE a.id=? AND t.id=? AND t.room=? AND t.role=? AND a.ended IS NULL
                AND t.state='running' AND a.codex_history=? AND coalesce(r.codex_history,p.codex_history)=a.codex_history""",
                (job['attempt'],job['id'],job['room'],job['role'],job['codex_history'])).fetchone())

    @staticmethod
    def _attach(db,rid,who,message,kind=''):
        """Route every eligible group post to the recipient's existing reply, if any."""
        target=db.execute("""SELECT id,peer,state,reference FROM turns
            WHERE room=? AND role=? AND question IS NULL AND state IN ('queued','running')
            ORDER BY (state='queued') DESC,id LIMIT 1""",(rid,who)).fetchone()
        if not target:
            return None
        tid=target['id']
        if target['state']=='queued':
            delivery='next' if target['reference'] else 'merged'
            # A direct request always requires an answer, even after a pending quota check.
            peer=target['peer']
            if not kind or (kind=='mention' and peer=='review'):
                peer=kind
            db.execute("""UPDATE turns SET peer=?,upto=?,stage='',updated=? WHERE id=?""",
                       (peer,message['seq'],now(),tid))
        else:
            # Do not send new material into a conversation with obsolete access.
            if db.execute("""SELECT 1 FROM attempts WHERE turn=? AND ended IS NULL
                    AND (codex_memory!=? OR gemini_memory!=? OR pure_mode!=? OR codex_history!=?)""",
                    (tid,*Store._turn_options(db,rid,who))).fetchone():
                return None
            waiting=db.execute("SELECT 1 FROM turn_mentions WHERE turn=? AND delivery='waiting'",(tid,)).fetchone()
            delivery='waiting' if waiting else 'pending'
            if not kind and target['peer']:
                db.execute("UPDATE turns SET peer='' WHERE id=?",(tid,))
        db.execute('INSERT INTO turn_mentions(turn,message,delivery) VALUES(?,?,?)',
                   (tid,message['id'],delivery))
        return target

    def pending_mentions(self,job):
        with self.db() as db:
            if job.get('seminar'):
                return self.seminar.pending(db,job)
            return [dict(m) for m in db.execute("""SELECT m.id,m.sender,m.body FROM turn_mentions x
                JOIN messages m ON m.id=x.message JOIN attempts a ON a.turn=x.turn
                WHERE x.turn=? AND a.id=? AND a.ended IS NULL AND m.room=? AND m.status='sent'
                AND x.delivery='pending' ORDER BY m.seq""",(job['id'],job['attempt'],job['room']))]

    def before_prompt(self,job):
        """Take the last public snapshot after client startup, just before sending."""
        if job['question'] is not None:
            return job
        with self.db(True) as db:
            if job.get('seminar'):
                return self.seminar.before_prompt(db,job)
            row=db.execute("""SELECT t.peer,r.seq FROM turns t JOIN attempts a ON a.turn=t.id
                              JOIN rooms r ON r.id=t.room WHERE t.id=? AND a.id=? AND a.ended IS NULL""",
                           (job['id'],job['attempt'])).fetchone()
            if not row:
                raise DeskError('这轮请求已停止。')
            if row['seq']==job['upto']:
                return job
            # New posts may already belong to a different permission scope.
            if db.execute("""SELECT 1 FROM turns WHERE room=? AND role=? AND question IS NULL
                             AND state='queued'""",(job['room'],job['role'])).fetchone() or (
                    self._turn_options(db,job['room'],job['role'])!=tuple(job[k] for k in
                    ('codex_memory','gemini_memory','pure_mode','codex_history'))):
                return job
            new=[]
            for m in db.execute("""SELECT m.sender,m.body,x.delivery FROM messages m
                    LEFT JOIN turn_mentions x ON x.message=m.id AND x.turn=?
                    WHERE m.room=? AND m.status='sent' AND m.seq>? ORDER BY m.seq""",
                    (job['id'],job['room'],job['upto'])):
                item=dict(sender=m['sender'],body=m['body'])
                if m['sender']=='me' and m['delivery']=='pending':
                    item['requested']=True
                new.append(item)
            db.execute("UPDATE turn_mentions SET delivery='merged' WHERE turn=? AND delivery='pending'",(job['id'],))
            db.execute('UPDATE turns SET upto=? WHERE id=?',(row['seq'],job['id']))
            self.touch(db,job['room'],False)
            data=dict(job['context'],public=job['context']['public']+new)
            return dict(job,context=data,upto=row['seq'],direct_update=bool(job['peer'] and not row['peer']))

    def accept_mentions(self,job,messages,delivery):
        with self.db(True) as db:
            if not db.execute('SELECT 1 FROM attempts WHERE id=? AND turn=? AND ended IS NULL',
                              (job['attempt'],job['id'])).fetchone():
                raise DeskError('这轮请求已停止。')
            db.executemany("""UPDATE turn_mentions SET delivery=? WHERE turn=? AND message=?
                              AND delivery='pending'""",[(delivery,job['id'],m['id']) for m in messages])
            if job.get('seminar') and delivery=='steer':
                self.seminar.accept(db,job,messages)
            if delivery=='waiting':
                # Preserve order if a later mention arrived while turn/steer was in flight.
                db.execute("UPDATE turn_mentions SET delivery='waiting' WHERE turn=? AND delivery='pending'",
                           (job['id'],))
            self.touch(db,job['room'],False)

    def _queue_supplements(self,db,t):
        """Move unacknowledged mentions together. Never retry or discard the original answer."""
        rows=db.execute("""SELECT m.id,m.seq,m.sender,m.created,m.body FROM turn_mentions x
            JOIN messages m ON m.id=x.message WHERE x.turn=? AND x.delivery IN ('pending','waiting')
            AND m.room=? AND m.status='sent' ORDER BY m.seq""",(t['id'],t['room'])).fetchall()
        if not rows:
            return
        rid,who=t['room'],t['role']
        last=rows[-1]
        direct=any(m['sender']=='me' for m in rows)
        twin=twin_provider(self._profiles(db,rid))
        directed=any(recipient(m['body'],None,twin) in (who,'both') for m in rows)
        kind='' if direct else 'mention' if directed else 'review'
        existing=db.execute("""SELECT id,peer,reference FROM turns WHERE room=? AND role=?
                            AND question IS NULL AND state='queued' ORDER BY id LIMIT 1""",(rid,who)).fetchone()
        if not direct and (self._peer_mode(db,rid) not in ('auto',kind) or get_room(db,rid)['archived'] or
                db.execute("SELECT 1 FROM messages WHERE room=? AND sender='me' AND seq>?",
                           (rid,last['seq'])).fetchone() or (not existing and not self._reserve_peer(db,rid))):
            db.execute("""UPDATE turn_mentions SET delivery='skipped' WHERE turn=?
                          AND delivery IN ('pending','waiting')""",(t['id'],))
            return
        if existing:
            # A settings change can leave a separate, newer reply waiting for this role.
            if direct and existing['peer']:
                db.execute("UPDATE turns SET peer='',grant_epoch=?,stage='' WHERE id=?",
                           (t['grant_epoch'],existing['id']))
            db.execute("""UPDATE turn_mentions SET turn=?,delivery=? WHERE turn=?
                          AND delivery IN ('pending','waiting')""",
                       (existing['id'],'next' if existing['reference'] else 'merged',t['id']))
            return
        # reference links the supplement to the published question, never to a draft.
        tid=db.execute("""INSERT INTO turns(room,role,profile,upto,origin,reference,peer,grant_epoch,created,updated)
                        VALUES(?,?,?,?,?,?,?,?,?,?)""",
                       (rid,who,json.dumps(self._profiles(db,rid)[who]),last['seq'],last['id'],t['origin'],
                        kind,t['grant_epoch'] if direct else None,rows[0]['created'],now())).lastrowid
        db.execute("""UPDATE turn_mentions SET turn=?,delivery='next' WHERE turn=?
                      AND delivery IN ('pending','waiting')""",(tid,t['id']))

    @staticmethod
    def _reserve_peer(db,rid):
        # Charge for a new autonomous reply only. An in-flight delivery costs no extra round.
        return db.execute("""UPDATE rooms SET peer_count=peer_count+1 WHERE id=? AND
                          (peer_count<coalesce(peer_limit,(SELECT peer_limit FROM preferences WHERE id=1))
                          OR coalesce(peer_limit,(SELECT peer_limit FROM preferences WHERE id=1))=0)""",
                          (rid,)).rowcount==1

    def _queue_peer(self,db,rid,mid,resume=False):
        """Called in the publication transaction. Read only the final approved body."""
        r=get_room(db,rid)
        if resume and db.execute('SELECT 1 FROM study_steps s JOIN turns t ON t.id=s.turn WHERE t.answer=?',(mid,)).fetchone():
            return False
        if self.research.released(db,rid,mid):
            return True
        mode=self._peer_mode(db,rid)
        if r['paused'] or r['archived'] or mode=='off':
            return False
        source=db.execute("""SELECT m.*,t.origin,MAX(t.upto,COALESCE((SELECT max(u.seq) FROM turn_mentions x
            JOIN messages u ON u.id=x.message WHERE x.turn=t.id AND u.sender='me' AND x.delivery!='skipped'),0)) AS upto
            FROM messages m JOIN turns t ON t.answer=m.id
            WHERE m.id=? AND m.room=? AND m.status='sent' AND t.room=m.room AND t.state='done'
            AND t.question IS NULL AND t.role=m.sender""",(mid,rid)).fetchone()
        if not source or source['sender'] not in PEER:
            return False
        who=PEER[source['sender']]
        directed=recipient(source['body'],None,twin_provider(self._profiles(db,rid))) in (who,'both')
        if not directed and mode=='mention' and not resume:
            return False
        kind='mention' if directed else 'resume' if resume else 'review'
        profiles=self._profiles(db,rid)
        if (not profiles or db.execute("SELECT 1 FROM turns WHERE room=? AND origin=? AND role=?",
                                     (rid,mid,who)).fetchone() or
                db.execute('SELECT 1 FROM turn_mentions WHERE message=?',(mid,)).fetchone()):
            return False
        if not resume:
            # A superseded answer remains visible, but must not start a second chain.
            if (db.execute("""SELECT 1 FROM messages WHERE room=? AND sender='me'
                             AND status='sent' AND seq>?""",(rid,source['upto'])).fetchone() or
                    db.execute("""SELECT 1 FROM turns WHERE room=? AND role=? AND question IS NULL
                               AND reference=?""",(rid,source['sender'],source['origin'])).fetchone()):
                return False
            if self._attach(db,rid,who,source,kind):
                return True
        if not self._reserve_peer(db,rid):
            return False
        db.execute("""INSERT INTO turns(room,role,profile,upto,origin,peer,created,updated)
                      VALUES(?,?,?,?,?,?,?,?)""",
                   (rid,who,json.dumps(profiles[who]),r['seq'],mid,kind,now(),now()))
        return True

    def resume_peer(self,rid,mid):
        """Continue an older discussion without inventing a user message."""
        with self.db(True) as db:
            r=get_room(db,rid)
            check_open(r)
            rid=r['id']
            if (type(mid) is not int or not db.execute("""SELECT 1 FROM messages WHERE id=? AND room=?
                    AND status='sent' AND seq=?""",(mid,rid,r['seq'])).fetchone()):
                raise DeskError('讨论已有新消息，请查看最新进度。')
            if db.execute("""SELECT 1 FROM turns WHERE room=? AND question IS NULL
                             AND state IN ('running','queued')""",(rid,)).fetchone():
                raise DeskError('请等待当前回复完成。')
            db.execute("UPDATE rooms SET peer_count=0 WHERE id=?",(rid,))
            if not self._queue_peer(db,rid,mid,resume=True):
                raise DeskError('这条消息已处理或当前讨论未开启自动接话。')
            self.touch(db,rid,False)

    def _queue(self,db,rid,post):
        profiles=self._profiles(db,rid)
        if (not profiles or db.execute('SELECT 1 FROM turns WHERE origin=?',(post['id'],)).fetchone()
                or db.execute('SELECT 1 FROM turn_mentions WHERE message=?',(post['id'],)).fetchone()):
            return
        self.research.pause(db,rid,'已收到新消息，先处理你的补充。继续时会带上最近的群聊。')
        targets=[who for who in PEER if post['target'] in (who,'both')]
        attached={who:self._attach(db,rid,who,post) for who in targets}
        db.execute("""UPDATE rooms SET peer_count=(SELECT count(*) FROM turns WHERE room=?
                      AND peer!='' AND state='queued') WHERE id=?""",(rid,rid))
        r=get_room(db,rid)
        grant=None
        # Adding to an existing direct question does not spend a second confirmation round.
        if (r['policy']=='rounds' and r['rounds']>0 and
                any(not target or target['peer'] for target in attached.values())):
            grant=r['epoch']
            db.execute('UPDATE rooms SET rounds=rounds-1 WHERE id=?',(rid,))
        for who in targets:
            if attached[who]:
                if attached[who]['peer']:
                    db.execute('UPDATE turns SET grant_epoch=? WHERE id=?',(grant,attached[who]['id']))
            else:
                db.execute("""INSERT INTO turns(room,role,profile,upto,origin,grant_epoch,created,updated)
                            VALUES(?,?,?,?,?,?,?,?)""",
                            (rid,who,json.dumps(profiles[who]),post['seq'],post['id'],grant,now(),now()))

    def aside(self,rid,who,body,reference=None):
        clean(body,MAX_BODY)
        with self.db(True) as db:
            room=get_room(db,rid)
            rid=room['id']
            check_open(room)
            profiles=self._profiles(db,rid)
            if who not in PEER or not profiles:
                raise DeskError('请先选择本次讨论的两位助手。')
            if reference is not None and (type(reference) is not int or not db.execute(
                    "SELECT 1 FROM messages WHERE room=? AND id=? AND status='sent'",(rid,reference)).fetchone()):
                raise DeskError('只能引用本次讨论已发布的消息。')
            if db.execute("""SELECT 1 FROM turns WHERE room=? AND role=? AND question IS NOT NULL
                          AND state IN ('queued','running')""",(rid,who)).fetchone():
                raise DeskError('请等这位助手回答后再追问。')
            tid=db.execute("""INSERT INTO turns(room,role,profile,upto,question,reference,created,updated)
                            VALUES(?,?,?,?,?,?,?,?)""",
                            (rid,who,json.dumps(profiles[who]),room['seq'],body,reference,now(),now())).lastrowid
            self.touch(db,rid,False)
            return tid

    def change_turn(self,rid,tid,retry=False):
        if type(tid) is not int:
            raise DeskError('未找到这条请求。')
        with self.db(True) as db:
            room=get_room(db,rid)
            check_open(room)
            row=db.execute('SELECT * FROM turns WHERE room=? AND id=?',(rid,tid)).fetchone()
            if not row:
                raise DeskError('请求已不存在。')
            if self.seminar.exists(db,room['id']):
                raise DeskError('请在研讨模式操作。')
            if db.execute('SELECT 1 FROM study_steps WHERE turn=?',(tid,)).fetchone():
                if retry:
                    raise DeskError('请在联合研讨中继续，避免重复发言。')
                self.research.pause(db,rid,'本步已停止，可以重新开始这一步。')
            if retry and row['state'] in ('failed','cancelled','limited'):
                if row['peer'] and (room['archived'] or row['upto']!=room['seq'] or
                        self._peer_mode(db,rid) not in ('auto',row['peer']) or
                        db.execute("""SELECT 1 FROM turns WHERE room=? AND question IS NULL
                                      AND state IN ('queued','running')""",(rid,)).fetchone()):
                    raise DeskError('自动接话的条件已变化，请重新发言。')
                if row['question'] and db.execute("""SELECT 1 FROM turns WHERE room=? AND role=?
                        AND question IS NOT NULL AND state IN ('running','queued')""",(rid,row['role'])).fetchone():
                    raise DeskError('请等待当前追问完成。')
                profile=self._profiles(db,rid)[row['role']]
                if row['state']=='limited':
                    db.execute('UPDATE rooms SET peer_count=peer_count+1 WHERE id=?',(rid,))
                db.execute("""UPDATE turns SET state='queued',profile=?,error='',stage='',summary='',updated=?,
                              grant_epoch=CASE WHEN (SELECT rounds FROM rooms WHERE id=?)>0 THEN grant_epoch END
                              WHERE id=?""",(json.dumps(profile),now(),rid,tid))
            elif not retry and row['state'] in ('queued','running'):
                if row['peer'] and row['peer']!='study':
                    self._cancel_peers(db,rid,ordinary=True)
                else:
                    db.execute("UPDATE turns SET state='cancelled',updated=? WHERE id=?",(now(),tid))
            else:
                raise DeskError('请求状态已变化，请刷新。')
            self.touch(db,rid,False)

    def interrupt_turns(self):
        # Never silently replay a possibly billable request after a crash or normal quit.
        with self.db(True) as db:
            self.seminar.interrupt(db)
            db.execute("""UPDATE studies SET state='paused',note='上次研讨中断，确认后可继续。'
                        WHERE state='active' AND id IN (SELECT s.study FROM study_steps s JOIN turns t
                        ON s.turn=t.id WHERE t.state IN ('queued','running'))""")
            db.execute("""UPDATE rooms SET version=version+1 WHERE id IN
                        (SELECT room FROM turns WHERE state IN ('queued','running'))""")
            db.execute("UPDATE turns SET state='cancelled',updated=? WHERE state IN ('queued','running')",(now(),))

    def waiting(self,room):
        with self.db() as db:
            return [tuple(r) for r in db.execute("""SELECT DISTINCT room,role,question IS NOT NULL FROM turns
                     WHERE state='queued' AND (? IS NULL OR room=?)""",(room,room))]

    def claim(self,who,checked=None,room=None,private=None):
        with self.db(True) as db:
            # Both recipients may answer concurrently. Only a new autonomous
            # invocation needs the quota and pending-publication gates.
            row=db.execute("""SELECT t.*,r.seq AS current_seq FROM turns t JOIN rooms r ON t.room=r.id
                WHERE t.role=? AND t.state='queued' AND r.paused=0 AND (? IS NULL OR t.room=?)
                AND (? IS NULL OR (t.question IS NOT NULL)=?)
                AND NOT EXISTS (SELECT 1 FROM turns a WHERE a.room=t.room AND a.role=t.role AND a.state='running'
                                AND (a.question IS NULL)=(t.question IS NULL))
                AND (t.peer='' OR (r.archived=0 AND NOT EXISTS (
                    SELECT 1 FROM turns a JOIN messages m ON a.answer=m.id WHERE a.room=t.room
                    AND m.status='pending' AND a.upto>=coalesce((SELECT max(seq) FROM messages
                        WHERE room=t.room AND sender='me' AND status='sent'),0))))
                ORDER BY t.id LIMIT 1""",(who,room,room,private,private)).fetchone()
            if not row:
                return
            rid=row['room']
            if who not in PEER:
                return self.seminar.claim(db,row)
            twin=twin_provider(self._profiles(db,rid))
            study=self.research.context(db,row['id'])
            if study:
                run=self.research._live(db,rid)
                if not run or run['id']!=study['id'] or (run['deadline'] and run['deadline']<=now()):
                    self.research.pause(db,rid,'已到用时上限，下一步尚未开始。')
                    db.execute("UPDATE turns SET state='cancelled',updated=? WHERE id=?",(now(),row['id']))
                    self.touch(db,rid,False)
                    return {'held':True}
            if row['peer']:
                # Release the transaction before I/O. Recheck identity, settings and
                # the published sequence before accepting the worker's observation.
                limit,raw,count=db.execute("""SELECT coalesce(r.peer_limit,p.peer_limit),
                    coalesce(r.quota_stops,p.quota_stops),r.peer_count FROM rooms r
                    JOIN preferences p ON p.id=1 WHERE r.id=?""",(rid,)).fetchone()
                rules=json.loads(raw)
                if twin:
                    rules={k:v for k,v in rules.items() if k.startswith(twin+':')}
                token=(row['id'],row['origin'],row['current_seq'],row['updated'],raw,limit)
                reason=''
                waiting=db.execute("""SELECT count(*) FROM turns WHERE room=? AND peer!=''
                                      AND state='queued'""",(rid,)).fetchone()[0]
                if limit and count-waiting>=limit:
                    reason='已到本轮接话上限。'
                elif rules:
                    if not checked or checked[0]!=token:
                        db.execute("UPDATE turns SET stage='正在检查剩余额度' WHERE id=?",(row['id'],))
                        self.touch(db,rid,False)
                        return dict(row,preflight=token,quota_stops=rules)
                    reason=checked[1]
                if reason:
                    if study:
                        self.research.pause(db,rid,reason)
                    self._cancel_peers(db,rid,ordinary=not study)
                    db.execute("""UPDATE turns SET state='limited',stage='',error=?,upto=? WHERE id=?""",
                               (reason,row['current_seq'],row['id']))
                    db.execute('UPDATE rooms SET peer_count=max(0,peer_count-?) WHERE id=?',(waiting,rid))
                    self.touch(db,rid,False)
                    return {'held':True}
            updates=db.execute("""SELECT m.id,m.sender,m.body,m.seq,x.delivery FROM turn_mentions x JOIN messages m ON m.id=x.message
                                    WHERE x.turn=? AND m.room=? AND m.status='sent' AND x.delivery!='skipped' ORDER BY m.seq""",
                                 (row['id'],rid)).fetchall()
            additions=[m for m in updates if m['delivery']!='merged']
            if row['question'] is None:
                row=dict(row,upto=row['current_seq'])
                db.execute("UPDATE turns SET upto=? WHERE id=?",(row['upto'],row['id']))
            started=now()
            db.execute("UPDATE turns SET state='running',stage='',updated=? WHERE id=?",(started,row['id']))
            codex_memory,gemini_memory,pure_mode,codex_history=self._turn_options(db,rid,who)
            attempt=db.execute("""INSERT INTO attempts(turn,profile,queued,started,codex_memory,gemini_memory,
                               pure_mode,codex_history) VALUES(?,?,?,?,?,?,?,?)""",
                               (row['id'],row['profile'],row['updated'],started,codex_memory,gemini_memory,
                                pure_mode,codex_history)).lastrowid
            self.touch(db,rid,False)
            # Bound older background, never truncate a still-unanswered burst.
            public=[]
            sequences=[]
            released={}
            previous_side=None
            size=0
            separate={m['seq'] for m in additions}
            required={m['id'] for m in updates if m['delivery']=='merged'}
            if row['origin']:
                required.add(row['origin'])
            original=(row['reference'] or row['origin']) if additions else None
            for m in db.execute("""SELECT m.id,m.sender,m.body,m.seq,m.edited,
                                   (SELECT a.id FROM turns t JOIN attempts a ON a.turn=t.id
                                    WHERE t.answer=m.id AND a.state='done' ORDER BY a.id DESC LIMIT 1) AS attempt
                                   FROM messages m WHERE m.room=? AND m.status='sent'
                                   AND m.seq<=? AND (m.seq>? OR m.id=? OR m.id IN
                                    (SELECT message FROM turn_mentions WHERE turn=? AND delivery='merged'))
                                   ORDER BY m.seq DESC""",(rid,row['upto'],row['upto']-48,row['origin'],row['id'])):
                if m['seq'] in separate or m['id']==original:
                    continue
                if len(public)>=2 and m['id'] not in required and size+len(m['body'])>32000:
                    continue
                item=dict(sender=m['sender'],body=m['body'])
                if m['sender']=='me' and m['id'] in required:
                    item['requested']=True
                public.append(item)
                sequences.append(m['seq'])
                if m['sender']==who and not m['edited'] and m['attempt']:
                    released[m['attempt']]=m['seq']
                size+=len(m['body'])
            data={'public':public[::-1]}
            if additions:
                # A follow-up can run in a fresh native conversation after a permission
                # change. Include the original prompt, never an unapproved response.
                origin=db.execute("""SELECT sender,body FROM messages WHERE id=? AND room=?
                                     AND status='sent'""",(row['reference'] or row['origin'],rid)).fetchone()
                if origin:
                    data['original']=dict(origin)
                data['mentions']=[dict(sender=m['sender'],body=m['body']) for m in additions]
                if any(m['delivery']=='next' for m in additions):
                    data['followup']=True
                db.execute("""UPDATE turn_mentions SET delivery='resume' WHERE turn=? AND delivery IN ('pending','waiting')""",
                           (row['id'],))
            scope='side' if row['question'] is not None else 'group'
            db.execute('INSERT OR IGNORE INTO workspaces VALUES (?,?,?,?)',
                       (rid,who,scope,secrets.token_hex(16)))
            folder=db.execute('SELECT folder FROM workspaces WHERE room=? AND role=? AND scope=?',
                              (rid,who,scope)).fetchone()[0]
            previous=db.execute("""SELECT t.id,a.id AS attempt,t.upto,h.native,h.totals,
                         a.state,a.codex_memory,a.gemini_memory,a.pure_mode,a.codex_history,m.status,m.edited,m.seq FROM session_history h
                         JOIN attempts a ON a.id=h.attempt JOIN turns t ON t.id=a.turn
                         LEFT JOIN messages m ON m.id=t.answer
                         WHERE t.room=? AND t.role=? AND (t.question IS NOT NULL)=?
                         ORDER BY a.id DESC LIMIT 1""",(rid,who,scope=='side')).fetchone()
            if previous and previous['state']=='done' and previous['status']=='sent' and not previous['edited']:
                released[previous['attempt']]=previous['seq']
            # Steered messages may be newer than the request sent at startup.
            consumed=[]
            if previous and scope=='group':
                consumed=[m[0] for m in db.execute("""SELECT DISTINCT m.seq FROM session_history h
                    JOIN attempts a ON a.id=h.attempt JOIN turn_mentions x ON x.turn=a.turn
                    JOIN messages m ON m.id=x.message WHERE h.native=? AND m.room=?
                    AND m.seq>? AND m.seq<=? AND x.delivery IN ('steer','resume','next')""",
                    (previous['native'],rid,previous['upto'],row['upto']))]
            last=db.execute("""SELECT a.id FROM turns t JOIN attempts a ON a.turn=t.id
                WHERE t.room=? AND t.role=? AND t.peer!='' AND t.state='silent'
                AND a.state='silent' ORDER BY a.id DESC LIMIT 1""",(rid,who)).fetchone()
            previous_silent=last[0] if last else None
            if row['question']:
                prev=db.execute("""SELECT a.id FROM turns t JOIN attempts a ON a.turn=t.id
                    WHERE t.room=? AND t.role=? AND t.id<? AND t.question IS NOT NULL
                    AND t.state='done' AND a.state='done' ORDER BY t.id DESC LIMIT 1""",(rid,who,row['id'])).fetchone()
                previous_side=prev[0] if prev else None
                data['question']=row['question']
                if row['reference']:
                    ref=db.execute("""SELECT sender,body FROM messages WHERE id=? AND room=? AND status='sent'""",
                                   (row['reference'],rid)).fetchone()
                    if ref:
                        data['quote']=dict(ref)
                history=[]
                for pair in db.execute("""SELECT question,reply FROM turns WHERE room=? AND role=? AND id<?
                        AND question IS NOT NULL AND state='done' ORDER BY id DESC LIMIT 8""",(rid,who,row['id'])):
                    if history and size+len(pair['question'])+len(pair['reply'])>64000:
                        break
                    history.append(dict(pair))
                    size+=len(pair['question'])+len(pair['reply'])
                data['private']=history[::-1]
            search,commands=db.execute("""SELECT coalesce(r.search,p.search),coalesce(r.commands,p.commands)
                                FROM rooms r CROSS JOIN preferences p WHERE r.id=? AND p.id=1""",(rid,)).fetchone()
            row=dict(row)
            row.pop('app_ref',None)
            if study and study['retry']:
                commands=False
            return dict(row,profile=json.loads(row['profile']),twin=twin,study=study,context=data,attempt=attempt,started=started,
                        folder=folder,previous=dict(previous) if previous else None,
                        codex_memory=codex_memory,gemini_memory=gemini_memory,pure_mode=pure_mode,codex_history=codex_history,
                        peer_enabled=self._peer_mode(db,rid)!='off',
                        search=bool(search),commands=bool(commands),sequences=sequences[::-1],
                        consumed=consumed,released=released,previousSide=previous_side,previousSilent=previous_silent)

    def progress(self,job,stage,summary='',metrics=None):
        with self.db(True) as db:
            # Late events from a cancelled attempt must not update its retry.
            if not db.execute("SELECT 1 FROM attempts WHERE id=? AND turn=? AND ended IS NULL",
                              (job['attempt'],job['id'])).fetchone():
                return
            if metrics is not None:
                db.execute('UPDATE attempts SET metrics=? WHERE id=?',
                           (json.dumps(metrics,ensure_ascii=False),job['attempt']))
            db.execute("UPDATE turns SET stage=?,summary=?,updated=? WHERE id=?",
                       (stage,summary,now(),job['id']))
            rid=job['room']
            before=db.execute('SELECT version FROM rooms WHERE id=?',(rid,)).fetchone()[0]
            start,end=self.progress_versions.get(rid,(0,0))
            self.touch(db,rid,False)
        # Cache after commit. A racing update or a process restart can only cause a full refresh.
        self.progress_versions[rid]=(start if before==end else before,before+1)

    def finish(self,job,body='',summary='',error='',silent=False,disconnected=False):
        with self.db(True) as db:
            t=db.execute("""SELECT t.* FROM turns t JOIN rooms r ON r.id=t.room
                            JOIN attempts a ON a.turn=t.id AND a.ended IS NULL
                            WHERE t.id=? AND t.state='running' AND paused=0 AND a.id=?""",
                         (job['id'],job['attempt'])).fetchone()
            if not t:
                return
            rid=t['room']
            if job.get('seminar'):
                return self.seminar.finish(db,t,job,body,error,disconnected)
            if disconnected and self.research.retry_disconnect(db,job,t,error):
                return 'retry'
            # A Codex review may have decided to pass just as the user addressed it.
            # Resume once as a direct question instead of silently losing that @mention.
            if silent and job['peer'] and not t['peer']:
                db.execute("""UPDATE turn_mentions SET delivery='pending' WHERE turn=? AND delivery IN ('steer','merged') AND message IN
                              (SELECT id FROM messages WHERE room=? AND sender='me')""",(t['id'],rid))
            self._queue_supplements(db,t)
            reply=answer=None
            if silent and job['pure_mode'] and t['peer'] in ('mention','resume') and not error:
                error='这轮需要回复，但助手没有发言。可手动重试。'
            state='failed' if error else 'done'
            if error:
                if job.get('study'):
                    self.research.pause(db,rid,'本步未完成。'+error[:180])
                raw=db.execute('SELECT metrics FROM attempts WHERE id=?',(job['attempt'],)).fetchone()
                metrics=dict(json.loads(raw[0]),failure=error[:350])
                db.execute('UPDATE attempts SET metrics=? WHERE id=?',
                           (json.dumps(metrics,ensure_ascii=False),job['attempt']))
            if silent and job['peer'] and not error:
                state='silent'
                summary=''
            elif not error:
                if t['question'] is not None:
                    reply=clean(body,None if job['pure_mode'] else MAX_BODY)
                else:
                    # A direct question inserted into a study step also needs the room's own release policy.
                    direct=(job.get('study') or {}).get('direct') if t['peer']=='study' else None
                    post=self._post(db,rid,t['role'],'both',body,grant=t['grant_epoch'],
                                    pure_output=job['pure_mode'],study_epoch=direct)
                    answer=post['id']
            db.execute("""UPDATE turns SET state=?,updated=?,answer=?,reply=?,error=?,summary=?
                          WHERE id=?""",(state,now(),answer,reply,error,summary,t['id']))
            if answer and post['status']=='sent':
                self._queue_peer(db,rid,answer)
            self.touch(db,rid,False)
