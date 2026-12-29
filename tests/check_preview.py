"""Exercise the final preview's bundled local service in a separate Home without model calls."""
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile


def check(app):
    source=Path(__file__).resolve().parents[1]/'src'
    contents=app.resolve()/'Contents'
    backend=contents/'Resources'/'app'
    info=plistlib.loads((contents/'Info.plist').read_bytes())
    original=plistlib.loads((source/'Info.plist').read_bytes())
    assert info['CFBundleIdentifier']=='local.tongzhuo.Desk.Preview'
    for key in ('CFBundleShortVersionString','CFBundleVersion','DeskProductVersion'):
        assert info[key]==original[key]
    expected={'desk.py','seminar.py','seminar_protocol.py','seminar_history.py','updater.py','build.zsh','bundle.txt','official.py','web/index.html','web/seminar.js','web/seminar.css'}
    bundled={path.relative_to(backend).as_posix() for path in backend.rglob('*') if path.is_file()}
    assert expected<=bundled
    assert bundled==set((source/'bundle.txt').read_text().splitlines())
    python=contents/'Resources/python/bin/python3.12'
    assert python.is_file() and not (contents/'Helpers/agy').exists() and not (contents/'Resources/agy.json').exists()
    for name in bundled:
        assert (source/name).read_bytes()==(backend/name).read_bytes(),name
    subprocess.run(['/usr/bin/codesign','--verify','--deep','--strict',str(app)],check=True)
    print('PASS signed preview matches source,',len(bundled),'resources, package',info['CFBundleShortVersionString'])
    with tempfile.TemporaryDirectory(prefix='desk-preview-') as tmp:
        home=Path(tmp)
        support=home/'Library'/'Application Support'
        env=dict(HOME=tmp,PATH='/usr/bin:/bin',LANG='en_US.UTF-8')
        def run(*requests):
            p=subprocess.run([python,'-IBS',str(backend/'desk.py'),'desktop','--offline-stats'],
                             input=''.join(json.dumps(x)+'\n' for x in requests),text=True,capture_output=True,
                             cwd=tmp,env=env,check=True,timeout=12)
            answers=[json.loads(line) for line in p.stdout.splitlines()]
            assert len(answers)==len(requests)
            return answers
        sync=dict(action='sync')
        prefs=dict(people=dict(chair=dict(history=dict(client=['test-project']))))
        start,saved,created,refused=run(sync,dict(action='seminar',op='defaults',config=prefs),
                                       dict(action='seminar',op='create'),dict(action='update',drafts=False))
        assert saved.get('ok')
        assert start['preview'] and start['appVersion']==info['DeskProductVersion'] and not start['rooms']
        assert '确认' in refused['error']
        room=created['room']
        view,=run(dict(sync,room=room))
        assert view['seminarPreferences']['mode']=='seminar' and view['seminarPreferences']['seminar']==room
        assert view['seminar']['state']=='planning' and not view['turns']
        people=view['seminar']['config']['people']
        assert people['chair']['history']==dict(client=['test-project'],desk='off')
        assert all(people[k]['history']==dict(client='off',desk='off') for k in ('a','b','scribe'))
        assert (support/'Tongzhuo-Preview'/'discussions.sqlite3').is_file()
        assert not (support/'Tongzhuo').exists() and not (home/'Applications').exists()
        subprocess.run(['/usr/bin/codesign','--verify','--deep','--strict',str(app)],check=True)
        print('PASS preview uses independent database, retains history scopes without sending and refuses production updates')


if __name__=='__main__':
    check(Path(sys.argv[1]))
