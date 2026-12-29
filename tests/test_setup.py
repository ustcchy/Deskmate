"""Run full installation in disposable homes. Nothing in the real home is changed."""
from pathlib import Path
import tempfile,subprocess,json,sys,os,unittest,shutil,importlib.util,plistlib
from unittest.mock import patch
BASE=Path(__file__).resolve().parents[1]
SRC=BASE/'src'
VERSION=plistlib.loads((SRC/'Info.plist').read_bytes())['CFBundleShortVersionString']
DIST=Path.home()/'Applications'
APP=DIST/'同桌'/f'同桌 {VERSION}.app' if (DIST/'同桌').exists() else DIST/'Trio'/f'Trio {VERSION}.app'
PKG=Path(os.environ.get('TEST_BUNDLE',str(APP))).absolute()
CODEX=shutil.which('codex')
class Installation(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='desk-test-')
        self.addCleanup(self.tmp.cleanup)
        self.home=Path(self.tmp.name).resolve()
        self.c=self.home/'.codex/config.toml'
        self.g=self.home/'.gemini/config/mcp_config.json'
        self.a=self.home/'.gemini/antigravity/mcp_config.json'
        self.runtime=self.home/'Library/Application Support/Tongzhuo'
        self.inst=self.runtime/'installed.json'
        self.codex=b'model = "placeholder"\n\n# Must survive\n[mcp_servers.previous]\ncommand = "/usr/bin/true"\n'
        for p in (self.c,self.g,self.a):p.parent.mkdir(parents=True)
        self.c.write_bytes(self.codex);self.c.chmod(0o600)
        self.g.write_bytes(b'');self.g.chmod(0o644)
        self.a.symlink_to(self.g)
        self.env={**os.environ,'HOME':str(self.home),'CODEX_HOME':str(self.c.parent)}
        self.runner=self.home/'kit/src/setup_local.py'
        self.runner.parent.mkdir(parents=True)
        for item in ['setup_local.py','releases.py','Info.plist']:
            shutil.copy(SRC/item,self.runner.parent/item)
        dist=self.home/'Applications/同桌'
        dist.mkdir(parents=True)
        subprocess.run(['/bin/cp','-cR',PKG,dist/f'同桌 {VERSION}.app'],check=True)
    def command(self,op,ok=0):
        proc=subprocess.run(['/usr/bin/python3','-I',str(self.runner),op],env=self.env,text=True,capture_output=True,cwd=str(self.home),timeout=12)
        self.assertEqual(proc.returncode,ok,(op,proc.stdout,proc.stderr))
        return proc.stdout
    def test_install_probes_uninstall(self):
        self.command('plan')
        self.assertFalse(self.runtime.exists())
        self.command('install');self.command('install');self.command('status')
        self.assertTrue(self.c.read_bytes().startswith(self.codex))
        self.assertTrue(self.a.is_symlink())
        self.assertEqual(self.a.read_bytes(),self.g.read_bytes())
        b=self.runtime/'backups'/json.loads(self.inst.read_text())['folder']
        self.assertEqual((b/'codex.before').read_bytes(),self.codex)
        self.assertEqual((b/'antigravity.before').read_bytes(),b'')
        for p in [b,self.runtime,b.parent]:
            self.assertEqual(p.stat().st_mode&0o777,0o700)
        for p in [b/'codex.before',b/'antigravity.before',self.c,self.g,self.inst]:
            self.assertEqual(p.stat().st_mode&0o777,0o600)
        self.assertEqual(self.c.read_text().count('[mcp_servers.tongzhuo]'),1)
        raw=subprocess.run([CODEX,'mcp','get','tongzhuo','--json'],capture_output=True,env=self.env,text=True,cwd=self.home,timeout=12)
        self.assertEqual(raw.returncode,0,raw.stderr[:400])
        codex=json.loads(raw.stdout)
        self.assertTrue(codex['enabled'])
        c=codex.get('transport',codex)
        g=json.loads(self.a.read_text())['mcpServers']['tongzhuo']
        self.assertEqual(g['args'][:-2],c['args'][:-2])
        proc=None
        for host,role in [(g,'gemini'),(c,'codex')]:
            self.assertEqual(host['command'],'/usr/bin/python3')
            self.assertEqual(host['args'][-2:], [role,'--registered'])
            self.assertTrue(Path(host['args'][1]).is_relative_to(self.home))
            req={'id':1,'jsonrpc':'2.0','method':'tools/list','params':{}}
            result=subprocess.run([host['command']]+host['args'],input=json.dumps(req)+'\n',text=True,capture_output=True,env=self.env,timeout=8)
            tool=json.loads(result.stdout)['result']['tools'][0]
            self.assertIn(role.capitalize() if role=='gemini' else 'Codex',tool['description'])
            self.assertEqual(tool['name'],'public_chat')
        self.assertFalse((self.runtime/'discussions.sqlite3').exists())
        for tag in ['codex','gemini']:
            mark=self.runtime/('listed-'+tag)
            self.assertTrue(mark.is_file())
            self.assertEqual(mark.read_bytes(),b'')
        proc=subprocess.Popen([c['command']]+c['args'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,env=self.env)
        def request():
            req={'id':9,'jsonrpc':'2.0','method':'tools/call','params':{'name':'public_chat','arguments':{'action':'join','room':'NOTHERE'}}}
            proc.stdin.write(json.dumps(req)+'\n');proc.stdin.flush()
            return json.loads(json.loads(proc.stdout.readline())['result']['content'][0]['text'])['error']
        try:
            self.assertIn('未找到',request())
            self.command('preview-remove')
            self.command('remove')
            self.assertIn('回退',request())
        finally:
            proc.stdin.close();proc.wait(timeout=3);proc.stdout.close()
        self.command('remove')
        self.assertFalse(self.inst.exists())
        self.assertEqual(self.c.read_bytes(),self.codex)
        self.assertEqual(self.g.read_bytes(),b'')
        self.assertTrue(self.a.is_symlink())
        self.assertEqual(self.g.stat().st_mode&0o777,0o644)
        self.assertEqual(self.c.stat().st_mode&0o777,0o600)
        self.assertTrue((self.runtime/'discussions.sqlite3').exists())
        self.command('install');self.command('remove')
    def test_real_rollback_launcher_in_temporary_home(self):
        self.command('install')
        cli=BASE/'tools/回退接入.command'
        for choice in ['n','y']:
            result=subprocess.run([str(cli)],env=self.env,input=choice+'\n',capture_output=True,text=True,timeout=12,cwd=self.home)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(self.inst.exists(),choice=='n')
        self.assertEqual(self.c.read_bytes(),self.codex)
        self.assertEqual(self.g.read_bytes(),b'')
    def test_preserve_later_changes(self):
        original={'other':42,'mcpServers':{'other-server':{'command':'/usr/bin/true','env':{'DUMMY':'fixture'}}}}
        self.g.write_text(json.dumps(original))
        self.command('install')
        extra='\n[projects."/test"]\ntrust_level = "trusted"\n'
        with self.c.open('a') as c:c.write(extra)
        merged=json.loads(self.g.read_text())
        merged['mcpServers']['later']={'command':'/usr/bin/false'}
        merged['changed']='中文'
        self.g.write_text(json.dumps(merged))
        self.command('remove')
        del merged['mcpServers']['tongzhuo']
        self.assertEqual(json.loads(self.g.read_text()),merged)
        self.assertEqual(self.c.read_text(),self.codex.decode()+extra)
    def test_do_not_clobber_changed_or_conflicting_server(self):
        self.command('install')
        self.g.write_text(self.g.read_text().replace('/usr/bin/python3','/usr/bin/true'))
        cc,gg=self.c.read_bytes(),self.g.read_bytes()
        self.command('remove',2)
        self.assertEqual((cc,gg),(self.c.read_bytes(),self.g.read_bytes()))
    def test_conflicts(self):
        self.g.write_text('{"mcpServers":{"tongzhuo":{}}}')
        self.command('install',2)
        self.assertEqual(self.c.read_bytes(),self.codex)
        self.g.write_text('{oops')
        self.command('install',2)
        self.assertEqual(self.c.read_bytes(),self.codex)
        self.g.write_bytes(b'')
        self.a.unlink();self.a.symlink_to(self.c)
        self.command('install',2)
        self.assertEqual(self.c.read_bytes(),self.codex)
    def test_restore_first_if_second_write_fails(self):
        with patch.dict(os.environ,self.env):
            spec=importlib.util.spec_from_file_location('settings',self.runner)
            lib=importlib.util.module_from_spec(spec)
            mask=os.umask(0o077)
            try:spec.loader.exec_module(lib)
            finally:os.umask(mask)
            self.assertEqual(lib.CONFIGS['codex'],self.c)
            raw=lib.current()
            planned=lib.desired(raw)
            original=lib.replace_file
            def fail(path,before,after):
                if path==self.g:raise OSError('deliberate test failure')
                return original(path,before,after)
            with patch.object(lib,'replace_file',fail),self.assertRaises(OSError):
                lib.change_pair(raw,planned)
            self.assertEqual(raw,lib.current())

if __name__=='__main__':unittest.main(verbosity=2)
