"""Windows API transport. Key editing is available only via the native dialog pipe."""
import hashlib
import http.client
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from api_agents import DEEPSEEK, endpoint
from store import DeskError
from windows_runtime import data_dir, regular, write_private

LIMIT = 4_000_000


def protect(data, entropy, decrypt=False):
    """Current user's DPAPI, with the provider and complete base address bound to the blob."""
    import ctypes as c
    from ctypes import wintypes as wt

    class Blob(c.Structure):
        _fields_ = [('size', wt.DWORD), ('data', c.c_void_p)]

    def blob(value):
        return Blob(len(value), c.cast(c.c_char_p(value), c.c_void_p))
    api = c.WinDLL('crypt32', use_last_error=True)
    method = api.CryptUnprotectData if decrypt else api.CryptProtectData
    src, salt, dst = blob(data), blob(entropy), Blob()
    if not method(c.byref(src), None, c.byref(salt), None, None, 1, c.byref(dst)):
        raise c.WinError(c.get_last_error())
    try:
        return c.string_at(dst.data, dst.size)
    finally:
        c.windll.kernel32.LocalFree(c.c_void_p(dst.data))


def service(request):
    provider = request.get('provider')
    if provider not in ('deepseek', 'custom'):
        raise DeskError('请选择 API 服务。')
    base = DEEPSEEK if provider == 'deepseek' else endpoint(request.get('base'))
    identity = ('Trio/' + provider + '/' + base).encode()
    path = data_dir() / 'Keys' / (hashlib.sha256(identity).hexdigest() + '.dpapi')
    return base, path, identity


def valid(token):
    return isinstance(token, str) and re.fullmatch(r'[!-~]{1,2048}', token)


def read_key(path, identity):
    try:
        if not 0 < regular(path).st_size <= 16384:
            raise ValueError
    except FileNotFoundError:
        return None
    key = protect(path.read_bytes(), identity, decrypt=True).decode('ascii')
    if not valid(key):
        raise ValueError
    return key


def key_action(request):
    base, path, identity = service(request)
    op = request.get('op')
    try:
        saved = read_key(path, identity)
        if op == 'status':
            return dict(status='saved' if saved else 'missing', base=base)
        if op == 'remove' and saved:
            path.unlink()
            return dict(status='removed')
        if op == 'set' and valid(request.get('key')):
            write_private(path, protect(request['key'].encode('ascii'), identity))
            return dict(status='saved')
        return dict(status='invalid')
    except (ValueError, OSError):
        return dict(status='failed')


def parse(status, raw, model, check):
    if status != 200:
        states = {401: 'login', 403: 'login', 402: 'balance', 429: 'busy', 400: 'model', 404: 'model'}
        return dict(state=states.get(status, 'redirect' if 300 <= status < 400 else 'network'))
    if len(raw) > LIMIT:
        return dict(state='unknown')
    try:
        data = json.loads(raw)
        if check:
            items = data['data']
            if not isinstance(items, list):
                raise ValueError
            return dict(state='ready' if any(i.get('id') == model for i in items) else 'model')
        choice = data['choices'][0]
        text = choice['message']['content']
        if choice['finish_reason'] != 'stop' or not isinstance(text, str) or not text.strip():
            return dict(state='partial')
        counts = data.get('usage') or {}
        usage = {k: counts[k] for k in ('total_tokens', 'prompt_tokens', 'completion_tokens')
                 if type(counts.get(k)) is int and 0 <= counts[k] < 2**50}
        return dict(state='ready', text=text, usage=usage)
    except (ValueError, AttributeError, TypeError, KeyError, IndexError, RecursionError):
        return dict(state='unknown' if check else 'partial')


def request(payload):
    base, path, identity = service(payload)
    official = payload['provider'] == 'deepseek'
    model, prompt = payload.get('model'), payload.get('prompt')
    if not isinstance(model, str) or not 0 < len(model) <= 160:
        return dict(state='model')
    try:
        key = read_key(path, identity)
    except (OSError, ValueError):
        return dict(state='config')
    if official and not key:
        return dict(state='key')
    uri = urlsplit(base)
    check = prompt is None
    headers = {'Accept': 'application/json', 'User-Agent': 'Trio'}
    if key:
        headers['Authorization'] = 'Bearer ' + key
    body = None
    if not check:
        data = dict(model=model, stream=False, messages=[dict(role='user', content=prompt)])
        if official:
            data['thinking'] = {'type': 'disabled'}
        body = json.dumps(data, ensure_ascii=False).encode()
        headers['Content-Type'] = 'application/json'
    timeout = 18 if check else 600
    if uri.scheme == 'https':
        import urllib.request
        from windows_runtime import loopback_proxies
        proxy = loopback_proxies(urllib.request.getproxies()).get('HTTPS_PROXY')
        if proxy and uri.hostname not in ('127.0.0.1', 'localhost', '::1'):
            tunnel = urlsplit(proxy)
            conn = http.client.HTTPSConnection(tunnel.hostname, tunnel.port, timeout=timeout)
            conn.set_tunnel(uri.hostname, uri.port or 443)
        else:
            conn = http.client.HTTPSConnection(uri.hostname, uri.port, timeout=timeout)
    else:
        # endpoint() accepts HTTP only for literal loopback or localhost.
        conn = http.client.HTTPConnection(uri.hostname, uri.port, timeout=timeout)
    try:
        conn.request('GET' if check else 'POST', uri.path + ('/models' if check else '/chat/completions'),
                     body, headers)
        with conn.getresponse() as response:
            raw = response.read(LIMIT + 1) if response.status == 200 else b''
            return parse(response.status, raw, model, check)
    finally:
        conn.close()


if __name__ == '__main__':
    try:
        result = request(json.load(sys.stdin.buffer))
    except Exception:
        # Never echo HTTP bodies, exceptions, keys, or prompts on either stream.
        result = dict(state='network')
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode())
