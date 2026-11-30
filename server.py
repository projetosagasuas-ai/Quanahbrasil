"""Quanahbrasil - servidor local.

Serve index.html em http://127.0.0.1:8765/ e guarda os dados em
eu-build-data.json (mesma pasta). Qualquer navegador do PC que abrir esse
endereço lê e grava o mesmo arquivo. Só aceita conexões do próprio PC.

Uso: python server.py   (ou dê dois cliques em "Abrir Quanahbrasil.bat")
"""
import datetime
import json
import os
import re
import shutil
import sys
import threading
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = 8765
PAGE = os.path.join(HERE, 'index.html')
DATA = os.path.join(HERE, 'eu-build-data.json')
BACKUPS = os.path.join(HERE, 'backups')
KEEP_BACKUPS = 30
MAX_BODY = 5 * 1024 * 1024
HOSTS = {f'127.0.0.1:{PORT}', f'localhost:{PORT}'}
ORIGINS = {'http://' + h for h in HOSTS}
URL = f'http://127.0.0.1:{PORT}/'
ASSET = re.compile(r'^/maps/(snap|thumb|mini|spr|bgm)/([A-Za-z0-9_-]+)\.(webp|jpg|png|mp3)$')
ASSET_TYPES = {'webp': 'image/webp', 'jpg': 'image/jpeg', 'png': 'image/png', 'mp3': 'audio/mpeg'}
lock = threading.Lock()


def etag_of(path):
    st = os.stat(path)
    return f'"{st.st_mtime_ns:x}-{st.st_size:x}"'


def daily_backup():
    """Antes da primeira gravação de cada dia, copia o arquivo atual para backups/."""
    if not os.path.exists(DATA):
        return
    os.makedirs(BACKUPS, exist_ok=True)
    name = f'eu-build-data-{datetime.date.today().isoformat()}.json'
    dest = os.path.join(BACKUPS, name)
    if not os.path.exists(dest):
        shutil.copy2(DATA, dest)
        old = sorted(f for f in os.listdir(BACKUPS) if f.startswith('eu-build-data-') and f.endswith('.json'))
        for f in old[:-KEEP_BACKUPS]:
            os.remove(os.path.join(BACKUPS, f))


class Handler(BaseHTTPRequestHandler):
    server_version = 'EUBuild/1'

    def log_message(self, *args):
        pass

    def allowed(self):
        if self.headers.get('Host', '') not in HOSTS:
            return False
        origin = self.headers.get('Origin')
        return origin is None or origin in ORIGINS

    def send(self, code, body=b'', ctype='application/json; charset=utf-8', extra=None):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        if 'Cache-Control' not in (extra or {}):
            self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if body and self.command != 'HEAD':
            self.wfile.write(body)

    def send_asset(self, kind, name, ext):
        try:
            fh = open(os.path.join(HERE, 'maps', kind, f'{name}.{ext}'), 'rb')
        except OSError:
            return self.send(404, b'{"error":"not found"}')
        with fh:
            size = os.fstat(fh.fileno()).st_size
            start, end, code = 0, size - 1, 200
            m = re.match(r'^bytes=(\d*)-(\d*)$', self.headers.get('Range', ''))
            if m and (m.group(1) or m.group(2)):
                if m.group(1):
                    start = int(m.group(1))
                    end = min(int(m.group(2) or end), end)
                else:
                    start = max(0, size - int(m.group(2)))
                if start > end:
                    return self.send(416, extra={'Content-Range': f'bytes */{size}'})
                code = 206
            fh.seek(start)
            body = fh.read(end - start + 1)
        extra = {'Accept-Ranges': 'bytes', 'Cache-Control': 'private, max-age=86400'}
        if code == 206:
            extra['Content-Range'] = f'bytes {start}-{end}/{size}'
        return self.send(code, body, ASSET_TYPES[ext], extra)

    def do_GET(self):
        if not self.allowed():
            return self.send(403, b'{"error":"forbidden"}')
        path = self.path.split('?', 1)[0]
        if path in ('/', '/index.html', '/eu-build.html'):
            try:
                with open(PAGE, 'rb') as fh:
                    return self.send(200, fh.read(), 'text/html; charset=utf-8')
            except OSError:
                return self.send(500, 'index.html não encontrado'.encode(), 'text/plain; charset=utf-8')
        m = ASSET.match(path)
        if m:
            return self.send_asset(*m.groups())
        if path == '/api/ping':
            return self.send(200, b'{"app":"eu-build"}')
        if path == '/api/data':
            with lock:
                if not os.path.exists(DATA):
                    return self.send(404, b'{"error":"no data yet"}')
                tag = etag_of(DATA)
                if self.headers.get('If-None-Match') == tag:
                    return self.send(304, extra={'ETag': tag})
                with open(DATA, 'rb') as fh:
                    body = fh.read()
            return self.send(200, body, extra={'ETag': tag})
        return self.send(404, b'{"error":"not found"}')

    do_HEAD = do_GET

    def do_PUT(self):
        if not self.allowed():
            return self.send(403, b'{"error":"forbidden"}')
        if self.path.split('?', 1)[0] != '/api/data':
            return self.send(404, b'{"error":"not found"}')
        if not self.headers.get('Content-Type', '').startswith('application/json'):
            return self.send(415, b'{"error":"json only"}')
        try:
            n = int(self.headers.get('Content-Length', '0'))
        except ValueError:
            n = -1
        if n <= 0 or n > MAX_BODY:
            return self.send(413, b'{"error":"bad size"}')
        raw = self.rfile.read(n)
        try:
            obj = json.loads(raw.decode('utf-8'))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return self.send(400, b'{"error":"invalid json"}')
        if not isinstance(obj, dict) or obj.get('v') != 2:
            return self.send(400, b'{"error":"not an eu-build file"}')
        text = json.dumps(obj, ensure_ascii=False, indent=1)
        with lock:
            daily_backup()
            tmp = DATA + '.tmp'
            with open(tmp, 'w', encoding='utf-8', newline='\n') as fh:
                fh.write(text)
            os.replace(tmp, DATA)
            tag = etag_of(DATA)
        return self.send(200, b'{"ok":true}', extra={'ETag': tag})


def already_running():
    try:
        with urllib.request.urlopen(URL + 'api/ping', timeout=1) as r:
            return b'eu-build' in r.read()
    except Exception:
        return False


def main():
    try:
        httpd = ThreadingHTTPServer(('127.0.0.1', PORT), Handler)
    except OSError:
        if already_running():
            print('O Quanahbrasil já está rodando. Abrindo o navegador...')
            webbrowser.open(URL)
            return
        print(f'A porta {PORT} está ocupada por outro programa.')
        sys.exit(1)
    print('Quanahbrasil rodando em', URL)
    print('Dados salvos em', DATA)
    print('Pode abrir esse endereço em qualquer navegador do PC.')
    print('Feche esta janela (ou Ctrl+C) para parar.')
    if '--no-browser' not in sys.argv:
        threading.Timer(0.4, webbrowser.open, args=(URL,)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
