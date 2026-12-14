"""Shared helpers: start isolated server / fake SMTP, HTTP client, result recorder."""
import base64, hashlib, json, os, socket, subprocess, sys, time, urllib.request, urllib.error, sqlite3, io, zipfile
from pathlib import Path
from urllib.parse import urlencode, unquote

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PY = sys.executable
TESTDATA = ROOT / 'docs' / 'archive' / 'test data'
REAL_DB = ROOT / 'data' / '經費管理.db'
DATA_DIR = ROOT / 'data'
RUN_ROOT = Path(os.environ['E2E_RUN_DIR']).resolve()


def is_within(path, parent):
    try:
        Path(path).resolve().relative_to(Path(parent).resolve())
        return True
    except ValueError:
        return False


def assert_isolated_db(path):
    resolved = Path(path).resolve()
    assert resolved != REAL_DB.resolve(), f'test DB points at production DB: {resolved}'
    assert not is_within(resolved, DATA_DIR), f'test DB must not be under data/: {resolved}'
    assert not is_within(resolved, ROOT), f'test artifacts must stay outside the repository: {resolved}'


def database_sha256():
    return hashlib.sha256(REAL_DB.read_bytes()).hexdigest() if REAL_DB.exists() else None


def find_free_port(exclude=()):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    return find_free_port(exclude) if port in exclude else port


assert not is_within(RUN_ROOT, ROOT), f'test artifacts must stay outside the repository: {RUN_ROOT}'


class Server:
    def __init__(self, db_path, port):
        self.db = Path(db_path); self.port = port; self.proc = None
        assert_isolated_db(self.db)

    def start(self):
        self.db.parent.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONUNBUFFERED='1')
        self.log = open(self.db.with_suffix('.log'), 'w', encoding='utf-8')
        self.proc = subprocess.Popen([PY, str(HERE / 'launch.py'), str(self.db), str(self.port)], stdout=self.log, stderr=subprocess.STDOUT, env=env, cwd=ROOT)
        last_error = None
        for _ in range(100):
            if self.proc.poll() is not None:
                break
            try:
                urllib.request.urlopen(f'http://127.0.0.1:{self.port}/api/health', timeout=1); return self
            except Exception as exc:
                last_error = exc
                time.sleep(0.2)
        self.stop()
        log_path = self.db.with_suffix('.log')
        details = log_path.read_text(encoding='utf-8', errors='replace') if log_path.exists() else '(log not created)'
        raise RuntimeError(f'server did not start; last health error {last_error!r}; log {log_path}:\n{details}')

    def stop(self):
        if self.proc: self.proc.terminate(); self.proc.wait(10); self.log.close()


class SMTP:
    def __init__(self, outdir, port):
        self.out = Path(outdir); self.port = port
    def start(self):
        self.out.mkdir(parents=True, exist_ok=True)
        self.proc = subprocess.Popen([PY, str(HERE / 'fake_smtp.py'), str(self.out), str(self.port)], stdout=subprocess.PIPE, text=True)
        self.proc.stdout.readline(); return self
    def stop(self): self.proc.terminate(); self.proc.wait(10)
    def messages(self): return sorted(self.out.glob('*.eml'))


class ApiError(Exception):
    def __init__(self, status, body): super().__init__(f'{status}: {body}'); self.status = status; self.body = body


class Client:
    def __init__(self, port): self.base = f'http://127.0.0.1:{port}'; self.port = port

    def raw(self, method, path, body=None, headers=None):
        req = urllib.request.Request(self.base + path, data=body, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=60) as r: return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e: return e.code, dict(e.headers), e.read()

    def get(self, path, **params):
        q = ('?' + urlencode(params, doseq=True)) if params else ''
        return self.raw('GET', path + q)

    def post(self, path, payload):
        st, h, b = self.raw('POST', path, json.dumps(payload).encode('utf-8'), {'Content-Type': 'application/json'})
        try: data = json.loads(b.decode('utf-8'))
        except Exception: data = b
        if st >= 400: raise ApiError(st, data.get('error') if isinstance(data, dict) else data)
        return data

    def act(self, op, **kw): return self.post('/api/action', dict(op=op, **kw))

    def err(self, op, **kw):
        """Expect failure; return the error message (or None if it unexpectedly succeeded)."""
        try: self.act(op, **kw); return None
        except ApiError as e: return e.body

    def data(self): return json.loads(self.get('/api/data')[2])

    def project(self, code):
        return next(p for p in self.data()['projects'] if p['code'] == code)

    @staticmethod
    def file(path_or_name, content=None):
        if content is None:
            p = Path(path_or_name); return {'name': p.name, 'data': base64.b64encode(p.read_bytes()).decode()}
        if isinstance(content, str): content = ('\ufeff' + content).encode('utf-8')
        return {'name': path_or_name, 'data': base64.b64encode(content).decode()}


class Results:
    def __init__(self, title):
        self.title = title; self.rows = []; self.section = ''
        self.timings = []; self._t0 = self._start = time.perf_counter()

    def _close_section(self):
        # #204 步驟 1：記錄上一個區段的耗時
        now = time.perf_counter()
        if self.section:
            self.timings.append({'section': self.section, 'seconds': round(now - self._t0, 1)})
            print(f'  （區段耗時 {now - self._t0:.1f} 秒）', flush=True)
        self._t0 = now

    def sec(self, name):
        self._close_section(); self.section = name; print(f'\n## {name}', flush=True)
    def check(self, name, cond, detail=''):
        self.rows.append({'section': self.section, 'name': name, 'ok': bool(cond), 'detail': str(detail)[:600]})
        print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + ('' if cond else f'  -> {str(detail)[:400]}'), flush=True)
        return bool(cond)
    def expect_error(self, name, msg, contains=None):
        ok = msg is not None and (contains is None or contains in msg)
        return self.check(name, ok, f'got: {msg!r}, expected error containing {contains!r}')
    def summary(self):
        self._close_section(); self.section = ''
        total = time.perf_counter() - self._start
        print(f'\n==== {self.title} 耗時最多的區段（總計 {total:.0f} 秒）')
        for t in sorted(self.timings, key=lambda t: -t['seconds'])[:10]:
            print(f"  {t['seconds']:>6.1f} 秒  {t['section']}")
        f = [r for r in self.rows if not r['ok']]
        print(f'\n==== {self.title}: {len(self.rows) - len(f)}/{len(self.rows)} passed, {len(f)} failed')
        return f
    def dump(self, path):
        Path(path).write_text(json.dumps(self.rows, ensure_ascii=False, indent=1), encoding='utf-8')
        Path(path).with_name(Path(path).stem + '_timings.json').write_text(json.dumps(self.timings, ensure_ascii=False, indent=1), encoding='utf-8')


def xlsx_sheets(content):
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(content))
    return {ws.title: ws for ws in wb.worksheets}


def table_rows(ws, values_only=True):
    """#195: rows of the table only; bullet notes sit below it after one blank row."""
    rows = list(ws.iter_rows(values_only=values_only))
    blank = lambda r: not any((v if values_only else v.value) not in (None, '') for v in r)
    return rows[:next((i for i, r in enumerate(rows) if blank(r)), len(rows))]


def pdf_text(content):
    from pypdf import PdfReader
    r = PdfReader(io.BytesIO(content)); return [p.extract_text() or '' for p in r.pages]
