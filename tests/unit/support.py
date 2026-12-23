"""單元測試共用工具（第 204 項步驟 2～3）。

不開伺服器、不開瀏覽器：直接在同一個 Python 程序裡呼叫 app.apply_action 與 ledger 函式。
每個測試從「空白基礎資料庫」複製一份自己的檔案（毫秒級），測試之間互不依賴，可單獨執行。
資料庫一律放在系統暫存區、repo 外；絕不碰正式資料庫 data/經費管理.db。
"""
import atexit
import hashlib
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / 'src'
REAL_DB = ROOT / 'data' / '經費管理.db'
sys.path.insert(0, str(SRC))

# 寄件密碼改存記憶體，避免寫入系統 keyring
import keyring  # noqa: E402
from keyring.backend import KeyringBackend  # noqa: E402


class MemoryKeyring(KeyringBackend):
    priority = 100
    store = {}
    def get_password(self, s, u): return self.store.get((s, u))
    def set_password(self, s, u, p): self.store[(s, u)] = p
    def delete_password(self, s, u): self.store.pop((s, u), None)


keyring.set_keyring(MemoryKeyring())

import app  # noqa: E402
import ledger  # noqa: E402

WORK = Path(tempfile.mkdtemp(prefix='project-expenses-unit-')).resolve()
atexit.register(shutil.rmtree, WORK, True)
_BASE = WORK / 'base.db'
_counter = 0


def _outside_repo(path):
    try:
        Path(path).resolve().relative_to(ROOT)
        return False
    except ValueError:
        return True


def _use(path):
    path = Path(path).resolve()
    assert path != REAL_DB.resolve() and _outside_repo(path), f'測試資料庫必須在 repo 外：{path}'
    app.DB_PATH = path


def real_db_hash():
    return hashlib.sha256(REAL_DB.read_bytes()).hexdigest() if REAL_DB.exists() else None


def _base():
    if not _BASE.exists():
        _use(_BASE)
        app.initialize()
    return _BASE


def fresh_db():
    """複製一份空白基礎資料庫給目前的測試使用。"""
    global _counter
    _counter += 1
    target = WORK / f't{_counter}' / '經費管理.db'
    target.parent.mkdir()
    shutil.copy2(_base(), target)
    _use(target)
    return target


class LedgerCase(unittest.TestCase):
    """每個測試一份獨立資料庫；提供建立專案、預算、核銷、流用的簡短寫法。"""

    SOURCE = '補助款'
    CATEGORY = '業務費'

    def setUp(self):
        self.db_path = fresh_db()

    # ---- 動作 ----
    def act(self, op, **kw):
        return app.apply_action(dict(op=op, **kw))

    def err(self, op, **kw):
        """預期失敗；回傳錯誤訊息（成功則回傳 None）。"""
        try:
            self.act(op, **kw)
        except Exception as e:  # noqa: BLE001 — 與伺服器相同，所有例外都轉成錯誤訊息
            return app.display_error(e)
        return None

    def db(self):
        db = sqlite3.connect(self.db_path)
        db.row_factory = sqlite3.Row
        return closing(db)

    # ---- 建立資料 ----
    def project(self, total=1000000, owners=('甲組',), subjects=('印刷費',), code='P1'):
        self.act('project_save', data=dict(name=f'測試{code}', code=code, start_date='2026/01/01', end_date='2027/12/31',
                                           total_budget=total, unit='測試單位', contact='聯絡人', phone='02-1234', email='p@example.test'))
        with self.db() as db:
            pid = db.execute('SELECT id FROM projects WHERE code=?', (code,)).fetchone()[0]
        self.act('reference_save_many', project_id=pid, kind='owner', values=list(owners))
        self.act('reference_save_many', project_id=pid, kind='subject', values=list(subjects))
        self.pid = pid
        return pid

    def budget(self, owner, subject, initial, source=None, category=None):
        return self.act('budget_save', data=dict(project_id=self.pid, source=source or self.SOURCE, owner=owner,
                                                 subject=subject, category=category or self.CATEGORY, initial=initial))

    def batch(self, submitted_date='', description='批次'):
        with self.db() as db:
            cur = db.execute('INSERT INTO reimbursement_batches(project_id,submitted_date,description) VALUES(?,?,?)',
                             (self.pid, submitted_date.replace('/', '-'), description))
            db.commit()
            return cur.lastrowid

    def expense_data(self, owner, subject, amount, batch_id=None, voucher_date='2026/02/01', **kw):
        return dict(project_id=self.pid, batch_id=batch_id, source=kw.pop('source', self.SOURCE), owner=owner, subject=subject,
                    category=kw.pop('category', self.CATEGORY), amount=amount, voucher_date=voucher_date, **kw)

    def expense(self, owner, subject, amount, batch_id=None, **kw):
        data = self.expense_data(owner, subject, amount, batch_id, **kw)
        res = self.act('expense_save', data=data)
        if res.get('confirmation_required'):
            res = self.act('expense_save', data=data, overspend_confirmed=True)
        assert res.get('ok') and not res.get('confirmation_required'), res
        return res

    def transfer_data(self, from_owner, from_subject, to_owner, to_subject, amount, status='planned', **kw):
        return dict(project_id=self.pid, status=status, date=kw.pop('date', '2026/05/01'), source=self.SOURCE,
                    from_owner=from_owner, from_subject=from_subject, from_category=self.CATEGORY,
                    to_owner=to_owner, to_subject=to_subject, to_category=self.CATEGORY, amount=amount, **kw)

    def transfer(self, *args, **kw):
        res = self.act('transfer_save', data=self.transfer_data(*args, **kw))
        assert res.get('ok'), res
        return res

    # ---- 讀取 ----
    def items(self):
        with closing(app.connect()) as db:
            return {(x['owner'], x['subject']): x for x in ledger.totals(db, self.pid)}

    def item(self, owner, subject):
        return self.items()[(owner, subject)]

    def cap_balance(self, *key):
        with closing(app.connect()) as db:
            return ledger.cap_state(db, self.pid)['balances'][key]


class GuardRealDb:
    """模組層級：測試前後比對正式資料庫 SHA-256。"""
    before = None

    @classmethod
    def start(cls):
        cls.before = real_db_hash()

    @classmethod
    def finish(cls):
        after = real_db_hash()
        if after != cls.before:
            raise AssertionError(f'正式資料庫 SHA-256 前後不一致：{cls.before} → {after}')
