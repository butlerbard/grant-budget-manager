"""Layer A + C: API-level end-to-end business flows and exported file verification."""
import base64, json, sqlite3, sys, time, io, zipfile, symtable, ast
import importlib.util
from urllib.parse import unquote
from datetime import date, timedelta
from pathlib import Path
from openpyxl import Workbook
from harness import *

for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, 'reconfigure'):
        stream.reconfigure(encoding='utf-8', errors='replace')

RUN = RUN_ROOT / 'api'; RUN.mkdir(parents=True, exist_ok=True)
real_hash_before = database_sha256()

PORT = find_free_port(); SMTP_PORT = find_free_port({PORT})
srv = Server(RUN / 'api.db', PORT).start()
smtp = SMTP(RUN / 'api_mail', SMTP_PORT).start()
class LegacyUnlockClient(Client):
    """#203 起存成已流用會自動鎖定。既有測試情境以「未鎖定」為前提：寫入後把這次新鎖定的流用解鎖。
    keep_lock=True 時保留鎖定，給 #203 自動鎖定測試用。"""
    keep_lock = False
    def act(self, op, **kw):
        if self.keep_lock or op not in ('transfer_save', 'transfer_bulk_execute', 'import_transfers'): return super().act(op, **kw)
        pid = int((kw.get('data') or {}).get('project_id') or kw.get('project_id') or 0)
        before = {t['id'] for t in self.data()['transfers'] if t['locked']}
        res = super().act(op, **kw)
        new = [t['id'] for t in self.data()['transfers'] if t['locked'] and t['id'] not in before and t['project_id'] == pid]
        if new: super().act('transfer_bulk_unlock', project_id=pid, ids=new)
        return res

c = LegacyUnlockClient(PORT); R = Results('API E2E')
TODAY = date.today()
N = TESTDATA / '正常情境'; X = TESTDATA / '匯入拒絕情境'


def mkproject(code, start='2026/01/01', end='2026/12/31', total=3000000, **kw):
    c.act('project_save', data=dict(name=kw.pop('name', f'測試專案{code}'), code=code, start_date=start, end_date=end, total_budget=total, unit='測試單位', contact='聯絡人', phone='02-1234', email='p@example.test', **kw))
    return c.project(code)['id']



def create_test_batch(project_id, submitted_date, description):
    with sqlite3.connect(srv.db) as db:
        cur=db.execute('INSERT INTO reimbursement_batches(project_id,submitted_date,description) VALUES(?,?,?)',(project_id,submitted_date.replace('/','-') if submitted_date else '',description))
        return cur.lastrowid


def migration_fixture(path, invalid_payee=False):
    db=sqlite3.connect(path)
    db.executescript('''
      PRAGMA foreign_keys=OFF;
      CREATE TABLE projects(id INTEGER PRIMARY KEY);
      CREATE TABLE budget_items(id INTEGER PRIMARY KEY);
      CREATE TABLE reimbursement_batches(id INTEGER PRIMARY KEY,project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,submitted_date TEXT DEFAULT '',description TEXT DEFAULT '',created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
      CREATE TABLE expenses(id INTEGER PRIMARY KEY,project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,voucher_date TEXT DEFAULT '',batch_id INTEGER REFERENCES reimbursement_batches(id) ON DELETE SET NULL,owner TEXT NOT NULL,source TEXT NOT NULL,subject TEXT NOT NULL,category TEXT NOT NULL DEFAULT '',amount REAL NOT NULL CHECK(amount>=0),note TEXT DEFAULT '',voided INTEGER NOT NULL DEFAULT 0,created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,budget_item_id INTEGER REFERENCES budget_items(id) ON DELETE RESTRICT);
      CREATE TABLE payees(id INTEGER PRIMARY KEY,expense_id INTEGER NOT NULL REFERENCES expenses(id) ON DELETE CASCADE,name TEXT NOT NULL,amount REAL NOT NULL);
      CREATE TABLE expense_delete_log(batch_id INTEGER,original_expense_id INTEGER);
      INSERT INTO projects(id) VALUES(1);
      INSERT INTO reimbursement_batches(id,project_id,submitted_date,description) VALUES(5,1,'2026-03-10','舊批次');
      INSERT INTO expenses(id,project_id,voucher_date,batch_id,owner,source,subject,category,amount,note,voided) VALUES(7,1,'2026-03-09',5,'甲組','補助款','雜支','業務費',50,'舊明細',1);
      INSERT INTO payees(id,expense_id,name,amount) VALUES(3,7,'舊付款對象',50);
      INSERT INTO expense_delete_log(batch_id,original_expense_id) VALUES(9,12);
      CREATE TRIGGER expense_budget_item_id AFTER INSERT ON expenses BEGIN SELECT CASE WHEN NEW.batch_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM reimbursement_batches WHERE id=NEW.batch_id) THEN RAISE(ABORT,'missing batch') END; END;
      CREATE TRIGGER expense_budget_item_id_update AFTER UPDATE ON expenses BEGIN SELECT 1 FROM reimbursement_batches; END;
      CREATE TRIGGER expense_batch_project_update AFTER UPDATE ON expenses BEGIN SELECT 1 FROM reimbursement_batches; END;
      CREATE TRIGGER expense_budget_fk_scope BEFORE UPDATE ON expenses BEGIN SELECT 1 FROM reimbursement_batches; END;
    ''')
    if invalid_payee: db.execute("INSERT INTO payees(id,expense_id,name,amount) VALUES(4,999,'違規關聯',1)")
    db.commit();db.close()


def run_id_upgrade(app, db):
    """#163: _upgrade_non_reusable_ids runs inside upgrade_database's transaction (foreign keys off)."""
    db.commit()  # close any implicit transaction, as the pre-#163 function did
    db.execute('PRAGMA foreign_keys=OFF')
    try:
        db.execute('BEGIN IMMEDIATE'); app._upgrade_non_reusable_ids(db); db.commit()
    except Exception:
        db.rollback(); raise
    finally:
        db.execute('PRAGMA foreign_keys=ON')


def check_legacy_id_upgrade():
    if str(ROOT/'src') not in sys.path:sys.path.insert(0,str(ROOT/'src'))  # app.py imports src/ledger.py
    spec=importlib.util.spec_from_file_location('migration_test_app',ROOT/'src'/'app.py')
    app=importlib.util.module_from_spec(spec);spec.loader.exec_module(app);globals()['MIGRATION_TEST_APP']=app
    valid_db=RUN/'legacy-upgrade.db';migration_fixture(valid_db)
    app.DB_PATH=valid_db
    with app.connect() as db: run_id_upgrade(app, db)
    with app.connect() as db:
        sql={r['name']:r['sql'] for r in db.execute("SELECT name,sql FROM sqlite_master WHERE type='table'")}
        good=('AUTOINCREMENT' in sql['reimbursement_batches'].upper() and 'AUTOINCREMENT' in sql['expenses'].upper()
              and tuple(db.execute('SELECT id,description FROM reimbursement_batches').fetchone())==(5,'舊批次'))
        expense=db.execute('SELECT id,batch_id,voided,note FROM expenses').fetchone()
        payee=db.execute('SELECT expense_id,name,amount FROM payees').fetchone()
        fk_ok=not list(db.execute('PRAGMA foreign_key_check'))
        db.execute("INSERT INTO reimbursement_batches(project_id,description) VALUES(1,'新批次')")
        next_batch=db.execute('SELECT last_insert_rowid()').fetchone()[0]
        db.execute("INSERT INTO expenses(project_id,batch_id,owner,source,subject,amount) VALUES(1,?,'甲組','補助款','新增',0)",(next_batch,))
        next_expense=db.execute('SELECT last_insert_rowid()').fetchone()[0]
        before=tuple(tuple(r) for r in db.execute("SELECT rootpage FROM sqlite_master WHERE type='table' AND name IN ('reimbursement_batches','expenses') ORDER BY name"))
        run_id_upgrade(app, db)
        after=tuple(tuple(r) for r in db.execute("SELECT rootpage FROM sqlite_master WHERE type='table' AND name IN ('reimbursement_batches','expenses') ORDER BY name"))
        stable=before==after
    R.check('130 舊 schema 保留資料、付款對象、作廢狀態與外鍵',good and tuple(expense)==(7,5,1,'舊明細') and tuple(payee)==(7,'舊付款對象',50) and fk_ok,(good,expense,payee,fk_ok))
    R.check('130 舊刪除紀錄 ID 推進新批次與明細編號',next_batch>9 and next_expense>12,(next_batch,next_expense))
    R.check('130 重複升級不重建資料表',stable)
    bad_db=RUN/'legacy-upgrade-rollback.db';migration_fixture(bad_db,invalid_payee=True);app.DB_PATH=bad_db
    failed=False
    try:
        with app.connect() as db: run_id_upgrade(app, db)
    except RuntimeError: failed=True
    with app.connect() as db:
        rolled_back=all('AUTOINCREMENT' not in db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?",(t,)).fetchone()[0].upper() for t in ('reimbursement_batches','expenses')) and db.execute('SELECT COUNT(*) FROM payees WHERE expense_id=999').fetchone()[0]==1
    R.check('130 外鍵檢查失敗時完整回滾舊結構與資料',failed and rolled_back,(failed,rolled_back))

def check_169():
    R.sec('S169 專有名詞改白話（第 169 項）')
    files = sorted(p for p in (ROOT / 'src').rglob('*') if p.suffix in ('.py', '.js', '.html', '.css') and '__pycache__' not in p.parts)
    hits = [(str(p.relative_to(ROOT)), i + 1) for p in files for i, line in enumerate(p.read_text(encoding='utf-8').splitlines()) if '控管組' in line or '圈存' in line]
    R.check('#169-B src/ 內不再出現「控管組」「圈存」', not hits, hits[:10])
    dup = [str(p.relative_to(ROOT)) for p in files if '規劃規劃' in p.read_text(encoding='utf-8')]
    R.check('#169-B 沒有「規劃規劃流出」重複字', not dup, dup)


def check_186_187():
    R.sec('S186 流用可流出扣待核銷')
    pid = mkproject('P-186', total=1000000)
    c.act('reference_save_many', project_id=pid, kind='owner', values=['甲組', '乙組'])
    c.act('reference_save_many', project_id=pid, kind='subject', values=['印刷費', '雜支', '國內旅費'])
    for owner, subject, amount in (('甲組', '印刷費', 100000), ('甲組', '雜支', 80000), ('甲組', '國內旅費', 50000), ('乙組', '印刷費', 20000)):
        c.act('budget_save', data=dict(project_id=pid, source='補助款', owner=owner, subject=subject, category='業務費', initial=amount))
    dated = create_test_batch(pid, '2026/03/01', '186 已核銷'); undated = create_test_batch(pid, '', '186 待核銷')
    def spend(owner, subject, amount, batch):
        res = c.act('expense_save', data=dict(project_id=pid, batch_id=batch, source='補助款', owner=owner, subject=subject, category='業務費', amount=amount, voucher_date='2026/03/01'))
        if res.get('confirmation_required'):
            res = c.act('expense_save', data=dict(project_id=pid, batch_id=batch, source='補助款', owner=owner, subject=subject, category='業務費', amount=amount, voucher_date='2026/03/01'), overspend_confirmed=True)
        return res
    spend('甲組', '印刷費', 30000, dated); spend('甲組', '印刷費', 90000, undated)
    spend('甲組', '雜支', 20000, dated); spend('甲組', '雜支', 10000, undated)
    c.act('transfer_save', data=dict(project_id=pid, status='planned', date='2026/04/01', source='補助款', from_owner='甲組', from_subject='雜支', from_category='業務費', to_owner='乙組', to_subject='印刷費', to_category='業務費', amount=30000))
    spend('乙組', '印刷費', 15000, dated); spend('乙組', '印刷費', 10000, undated)  # 超出預算的 5,000 由跨單位規劃流入支應（#187）
    p = item(pid, '甲組', '印刷費'); m = item(pid, '甲組', '雜支'); t = item(pid, '甲組', '國內旅費'); b = item(pid, '乙組', '印刷費')
    R.check('#186 甲印刷費：待核銷 90,000、可用餘額 −20,000', (p['pending_spent'], p['available_balance']) == (90000, -20000), (p['pending_spent'], p['available_balance']))
    R.check('#186 甲雜支可用 20,000、國內旅費可用 50,000（可流出依此由高到低）', (m['available_balance'], t['available_balance']) == (20000, 50000), (m['available_balance'], t['available_balance']))
    R.check('#186／#196 乙印刷費帳面 −5,000 由跨單位規劃補到可用 0、規劃流入 30,000（規劃後可用仍 25,000）', (b['balance'], b['available_balance'], b['planned_inbound'], b['available_balance'] - b['covered_in'] + b['planned_inbound']) == (-5000, 0, 30000, 25000), (b['balance'], b['available_balance'], b.get('planned_inbound'), b.get('covered_in')))
    X186 = dict(project_id=pid, date='2026/04/02', source='補助款', from_owner='甲組', from_subject='印刷費', from_category='業務費', to_category='業務費')
    R.expect_error('#188 可用餘額為負：已流用最多 0 元', c.err('transfer_save', data=dict(X186, status='executed', to_owner='甲組', to_subject='國內旅費', amount=80000)), '不能流出：最多 0 元，請改小金額')
    R.expect_error('#188 可用餘額為負：規劃中也最多 0 元', c.err('transfer_save', data=dict(X186, status='planned', to_owner='乙組', to_subject='印刷費', amount=10000)), '不能流出：最多 0 元，請改小金額')
    # 第 186 項規則下已存在的規劃流出（新規則已無法建立，直接寫入隔離資料庫模擬舊資料）：批次轉已流用仍列出不足並確認
    with sqlite3.connect(srv.db) as db:
        plan_print = db.execute("INSERT INTO transfers(project_id,date,source,from_owner,from_subject,from_category,to_owner,to_subject,to_category,from_budget_item_id,amount,status,note) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", (pid, '2026-04-03', '補助款', '甲組', '印刷費', '業務費', '乙組', '印刷費', '業務費', p['id'], 10000, 'planned', '舊資料')).lastrowid
    res = c.act('transfer_bulk_execute', project_id=pid, ids=[plan_print])
    R.check('#186 舊資料批次轉已流用：仍要求確認並列出之後會不夠的科目（甲印刷費 30,000）', res.get('confirmation_required') and any(x['subject'] == '印刷費' and x['owner'] == '甲組' and x['amount'] == 30000 for x in res.get('shortfalls', [])) and next(x for x in c.data()['transfers'] if x['id'] == plan_print)['status'] == 'planned', res)
    R.expect_error('#188 舊資料編輯規劃流用：最多只能改到可用餘額（0 元）', c.err('transfer_save', data=dict(X186, id=plan_print, status='planned', to_owner='乙組', to_subject='印刷費', amount=10000)), '不能流出：最多 0 元，請改小金額')

    R.sec('S188 流出上限＝可用餘額（第 188 項選項 C）')
    pid = mkproject('P-188', total=1000000)
    c.act('reference_save_many', project_id=pid, kind='owner', values=['甲組'])
    c.act('reference_save_many', project_id=pid, kind='subject', values=['印刷費', '雜支'])
    for subject, amount in (('印刷費', 50000), ('雜支', 0)):
        c.act('budget_save', data=dict(project_id=pid, source='補助款', owner='甲組', subject=subject, category='業務費', initial=amount))
    c.act('expense_save', data=dict(project_id=pid, batch_id=create_test_batch(pid, '2026/03/01', '188 已核銷'), source='補助款', owner='甲組', subject='印刷費', category='業務費', amount=20000, voucher_date='2026/03/01'))
    c.act('expense_save', data=dict(project_id=pid, batch_id=create_test_batch(pid, '', '188 待核銷'), source='補助款', owner='甲組', subject='印刷費', category='業務費', amount=10000))
    p = item(pid, '甲組', '印刷費')
    R.check('#188 印刷費：流用後預算 50,000、已核銷 20,000、待核銷 10,000 → 可用餘額 20,000', (p['budget'], p['confirmed_spent'], p['pending_spent'], p['available_balance']) == (50000, 20000, 10000, 20000), p)
    F188 = dict(project_id=pid, date='2026/04/01', source='補助款', from_owner='甲組', from_subject='印刷費', from_category='業務費', to_owner='甲組', to_subject='雜支', to_category='業務費')
    msg = '不能流出：最多 20,000 元，請改小金額'
    R.expect_error('#188 規劃中流出 20,001 被擋', c.err('transfer_save', data=dict(F188, status='planned', amount=20001)), msg)
    R.expect_error('#188 已流用流出 20,001 被擋', c.err('transfer_save', data=dict(F188, status='executed', amount=20001)), msg)
    csv188 = '流用日期,經費類別,流出單位,流出經費屬性,流出預算科目,流入單位,流入經費屬性,流入預算科目,流用金額,備註\n2026/04/01,補助款,甲組,業務費,印刷費,甲組,業務費,雜支,{},\n'
    pv = c.post('/api/preview-transfers', {'project_id': pid, 'files': [Client.file('t188.csv', csv188.format(20001))]})
    R.check('#188 匯入預覽流出 20,001 被擋，列次不重複', len(pv['errors']) == 1 and msg in pv['errors'][0] and pv['errors'][0].count('第 2 列') == 1, pv['errors'])
    R.expect_error('#188 匯入動作流出 20,001 被擋', c.err('import_transfers', project_id=pid, rows=[dict(date='2026/04/01', source='補助款', from_owner='甲組', from_category='業務費', from_subject='印刷費', to_owner='甲組', to_category='業務費', to_subject='雜支', amount=20001)]), '第 1 列「印刷費」' + msg)
    pv = c.post('/api/preview-transfers', {'project_id': pid, 'files': [Client.file('t188.csv', csv188.format(12000) + '2026/04/02,補助款,甲組,業務費,印刷費,甲組,業務費,雜支,9000,\n')]})
    R.check('#188 匯入預覽同批逐列扣減：12,000 通過、第二列 9,000 被擋（最多 8,000）', len(pv['rows']) == 1 and len(pv['errors']) == 1 and '不能流出：最多 8,000 元' in pv['errors'][0], (pv['rows'], pv['errors']))
    R.check('#188 被擋後資料不變', not [x for x in c.data()['transfers'] if x['project_id'] == pid], [x for x in c.data()['transfers'] if x['project_id'] == pid])
    res = c.act('transfer_save', data=dict(F188, status='planned', amount=20000))
    R.check('#188 規劃中流出 20,000 可儲存（等於可用餘額）', res.get('ok') and not res.get('confirmation_required'), res)
    plan188 = max(x['id'] for x in c.data()['transfers'] if x['project_id'] == pid)
    R.check('#188 規劃後可用餘額 0', item(pid, '甲組', '印刷費')['available_balance'] == 0, item(pid, '甲組', '印刷費'))
    res = c.act('transfer_save', data=dict(F188, id=plan188, status='planned', amount=20000, note='編輯'))
    R.check('#188 編輯同一筆規劃流用（加回自身保留額）可儲存', res.get('ok'), res)
    c.act('transfer_bulk_delete', project_id=pid, ids=[plan188])
    pending_id = next(e['id'] for e in c.data()['expenses'] if e['project_id'] == pid and e['amount'] == 10000)
    c.act('expense_bulk_void', project_id=pid, ids=[pending_id], voided=True)
    R.check('#188 作廢 10,000 待核銷後可用餘額 30,000', item(pid, '甲組', '印刷費')['available_balance'] == 30000, item(pid, '甲組', '印刷費'))
    res = c.act('transfer_save', data=dict(F188, status='executed', amount=25000))
    R.check('#188 作廢後已流用流出 25,000 可儲存', res.get('ok') and item(pid, '甲組', '印刷費')['budget'] == 25000 and item(pid, '甲組', '雜支')['budget'] == 25000, res)
    tid = max(x['id'] for x in c.data()['transfers'] if x['project_id'] == pid)
    R.expect_error('#188 編輯已流用：加回原 25,000 後最多 30,000', c.err('transfer_save', data=dict(F188, id=tid, status='executed', amount=30001)), '不能流出：最多 30,000 元，請改小金額')
    src_text = '\n'.join((ROOT / 'src' / n).read_text(encoding='utf-8') for n in ('app.py', 'ledger.py', 'static/app.js', 'static/budget-panel.js', 'static/terms.js'))
    R.check('#188-E src/ 不再出現「公司帳」「流用科目變更」「transfer-limit-warning」', all(w not in src_text for w in ('公司帳', '流用科目變更', 'transfer-limit-warning')), [w for w in ('公司帳', '流用科目變更', 'transfer-limit-warning') if w in src_text])

    R.sec('S187 跨單位規劃流入支應日期未填齊的核銷')
    pid = mkproject('P-187', total=1000000)
    c.act('reference_save_many', project_id=pid, kind='owner', values=['甲組', '乙組'])
    c.act('reference_save_many', project_id=pid, kind='subject', values=['雜支', '印刷費', '國內旅費'])
    for owner, subject, amount in (('甲組', '雜支', 50000), ('甲組', '印刷費', 0), ('乙組', '印刷費', 0)):
        c.act('budget_save', data=dict(project_id=pid, source='補助款', owner=owner, subject=subject, category='業務費', initial=amount))
    c.act('transfer_save', data=dict(project_id=pid, status='planned', date='2026/04/01', source='補助款', from_owner='甲組', from_subject='雜支', from_category='業務費', to_owner='乙組', to_subject='印刷費', to_category='業務費', amount=5000))
    plan = max(x['id'] for x in c.data()['transfers'] if x['project_id'] == pid)
    tr = lambda: next(x for x in c.data()['transfers'] if x['id'] == plan)
    R.check('#187 跨單位規劃流用標示可支應', tr()['supports_undated'] is True, tr())
    wait_batch = create_test_batch(pid, '', '187 等待核准')
    def exp(batch, amount, eid=None, voucher='2026/03/01', owner='乙組', subject='印刷費'):
        data = dict(project_id=pid, batch_id=batch, source='補助款', owner=owner, subject=subject, category='業務費', amount=amount, voucher_date=voucher)
        if eid: data['id'] = eid
        return data
    res = c.act('expense_save', data=exp(wait_batch, 5000))
    if res.get('confirmation_required'): res = c.act('expense_save', data=exp(wait_batch, 5000), overspend_confirmed=True)
    eid = res.get('id')
    R.check('#187 乙剩 0：規劃中 5,000 時可記 5,000 日期空白核銷', bool(eid) and next(x for x in c.data()['expenses'] if x['id'] == eid)['dates_incomplete'], res)
    R.expect_error('#187 再記 1 元日期空白核銷被擋', c.err('expense_save', data=exp(wait_batch, 1)), '不夠')
    filled = create_test_batch(pid, '2026/03/01', '187 已填日期')
    R.expect_error('#187 編輯：把該筆移到日期齊全批次被擋（要等流用）', c.err('expense_save', data=exp(filled, 5000, eid)), '要等')
    future = (TODAY + timedelta(days=3)).strftime('%Y/%m/%d')
    future_batch = create_test_batch(pid, future, '187 未來登錄日期')
    R.expect_error('#187 未來登錄日期視為日期齊全：被擋', c.err('expense_save', data=exp(future_batch, 5000, eid)), '要等')
    R.expect_error('#187 批次面板填登錄日期：先擋下，不先詢問科目超支', c.err('batch_save', data=dict(id=wait_batch, project_id=pid, submitted_date='2026/03/01', description='187 等待核准')), '要等')
    R.expect_error('#187 批次面板填登錄日期：已確認科目超支仍被擋', c.err('batch_save', data=dict(id=wait_batch, project_id=pid, submitted_date='2026/03/01', description='187 等待核准'), overspend_confirmed=True), '要等')
    R.check('#187 擋下後核銷仍為日期空白', next(x for x in c.data()['expenses'] if x['id'] == eid)['dates_incomplete'] and next(x for x in c.data()['batches'] if x['id'] == wait_batch)['submitted_date'] in ('', None))
    edit = lambda amount, **kw: dict(id=plan, project_id=pid, status='planned', date='2026/04/01', source='補助款', from_owner=kw.get('from_owner', '甲組'), from_subject=kw.get('from_subject', '雜支'), from_category='業務費', to_owner=kw.get('to_owner', '乙組'), to_subject='印刷費', to_category='業務費', amount=amount)
    R.expect_error('#187／#193 規劃流用調低為 4,000 被擋：訊息與畫面一致寫最少 5,000', c.err('transfer_save', data=edit(4000)), '不能修改：最少 5,000 元，請改大金額（乙組已有待核銷要用這筆錢')
    R.expect_error('#187 規劃流用改流入甲組被擋', c.err('transfer_save', data=edit(5000, to_owner='甲組')), '超支')
    lim187 = c.act('transfer_limit', data=edit(5000))
    R.check('#193 試算：編輯此規劃可填 5,000～上限，並說明最少的原因', lim187.get('min') == 5000 and lim187.get('max', 0) >= 5000 and '乙組已有待核銷要用這筆錢' in lim187.get('min_reason', ''), lim187)
    R.check('#193 試算的最少可存：改成 5,000 不被擋', c.err('transfer_save', data=edit(5000)) is None)
    R.expect_error('#187 刪除規劃流用被擋：刪除後乙組會超支 5,000 元', c.err('transfer_bulk_delete', project_id=pid, ids=[plan]), '刪除後乙組會超支 5,000 元')
    src_item = item(pid, '甲組', '雜支')['id']
    imp = c.act('deletion_impact', project_id=pid, entity='budget', ids=[src_item])
    R.check('#187 刪除流出預算明細（連帶刪規劃流用）預覽不可刪除', not imp['deletable'], imp.get('blocking') or imp)
    R.expect_error('#187 刪除流出預算明細被後端擋下', c.err('budget_bulk_delete', project_id=pid, ids=[src_item]), '超支')
    R.check('#187 擋下後規劃流用仍存在且為 5,000', tr()['status'] == 'planned' and tr()['amount'] == 5000, tr())
    res = c.act('budget_save', data=dict(project_id=pid, source='補助款', owner='乙組', subject='國內旅費', category='業務費', initial=0))
    R.check('#187 乙靠規劃流入時，新增 0 元預算明細不被單位檢查誤擋', res.get('ok'), res)
    csv_text = '登錄日期,憑證日期,經費類別,單位,經費屬性,預算科目,核銷金額,批次說明,付款對象,分配金額,備註\n2026/03/02,2026/03/02,補助款,乙組,業務費,印刷費,1,187 匯入,,,\n'
    try:
        pv = c.post('/api/preview-expenses', {'project_id': pid, 'files': [Client.file('187.csv', csv_text)]}); preview_blocked = bool(pv.get('errors'))
    except ApiError:
        preview_blocked = True
    R.check('#187 匯入預覽：乙日期齊全 1 元被擋', preview_blocked, locals().get('pv'))
    # 同單位（同控管組）規劃流用不可支應，且圈存仍保護
    c.act('transfer_save', data=dict(project_id=pid, status='planned', date='2026/04/05', source='補助款', from_owner='甲組', from_subject='雜支', from_category='業務費', to_owner='甲組', to_subject='印刷費', to_category='業務費', amount=10000))
    same = max(x['id'] for x in c.data()['transfers'] if x['project_id'] == pid)
    d = c.data(); rooms = d['cap_rooms'][str(pid)]
    jia_combo = rooms['combo'][json.dumps(['甲組', '補助款', '業務費'], ensure_ascii=False, separators=(',', ':'))]
    R.check('#187 同單位規劃流用不標示可支應，甲控管組可支應流入為 0', next(x for x in d['transfers'] if x['id'] == same)['supports_undated'] is False and jia_combo['inbound'] == 0, (jia_combo,))
    R.check('#187 對照視窗用的規劃流入含同單位（甲印刷費 10,000）', item(pid, '甲組', '印刷費')['planned_inbound'] == 10000, item(pid, '甲組', '印刷費').get('planned_inbound'))
    jia_wait = create_test_batch(pid, '', '187 甲待核銷')
    R.expect_error('#187 甲日期空白 35,001 被擋（同單位圈存仍保護）', c.err('expense_save', data=exp(jia_wait, 35001, owner='甲組', subject='雜支')), '')
    res = c.act('expense_save', data=exp(jia_wait, 35000, owner='甲組', subject='雜支'))
    if res.get('confirmation_required'): res = c.act('expense_save', data=exp(jia_wait, 35000, owner='甲組', subject='雜支'), overspend_confirmed=True)
    R.check('#187 甲日期空白 35,000 可記（50,000 − 5,000 − 10,000）', res.get('ok') and res.get('id'), res)
    c.act('expense_bulk_delete', project_id=pid, ids=[res['id']]) if res.get('id') else None
    # 核准：轉已流用 → 可轉回規劃中 → 再轉已流用 → 補日期 → 不可轉回
    c.act('transfer_bulk_execute', project_id=pid, ids=[plan], confirm_missing_budget_items=True)
    R.check('#187 規劃流用轉為已流用成功', tr()['status'] == 'executed', tr())
    res = c.act('transfer_bulk_plan', project_id=pid, ids=[plan])
    if res.get('confirmation_required'): res = c.act('transfer_bulk_plan', project_id=pid, ids=[plan], confirm_overdraw=True)
    R.check('#187 乙核銷日期空白時，已流用可轉回規劃中', tr()['status'] == 'planned' and not res.get('blocked'), res)
    c.act('transfer_bulk_execute', project_id=pid, ids=[plan], confirm_missing_budget_items=True)
    res = c.act('batch_save', data=dict(id=wait_batch, project_id=pid, submitted_date='2026/03/01', description='187 等待核准'))
    if res.get('confirmation_required'): res = c.act('batch_save', data=dict(id=wait_batch, project_id=pid, submitted_date='2026/03/01', description='187 等待核准'), overspend_confirmed=True)
    e = next(x for x in c.data()['expenses'] if x['id'] == eid)
    R.check('#187 流用已流用後補登錄日期成功，核銷變已核銷', res.get('ok') and not e['dates_incomplete'] and e['status'] == 'confirmed', (res, e['status']))
    res = c.act('transfer_bulk_plan', project_id=pid, ids=[plan])
    R.check('#187 乙核銷日期已填齊時，不可轉回規劃中', bool(res.get('blocked')) and tr()['status'] == 'executed', res)
    b = item(pid, '乙組', '印刷費')
    R.check('#187 乙印刷費已核銷 5,000、預算 5,000（對帳一致）', (b['confirmed_spent'], b['budget']) == (5000, 5000), (b['confirmed_spent'], b['budget']))
    res = c.act('budget_save', data=dict(project_id=pid, source='補助款', owner='甲組', subject='國內旅費', category='業務費', initial=1000))
    R.check('#187 合法資料存在時，無關預算新增不被誤擋', res.get('ok'), res)

def check_191():
    R.sec('S191 同單位規劃流用：補已超支的部分不重複保留（第 191 項）')
    pid = mkproject('P-191', total=1000000)
    c.act('reference_save_many', project_id=pid, kind='owner', values=['丙單位'])
    subjects = (('印刷費', 36900), ('講座鐘點費', 17846), ('膳費', 0), ('出席費', 0), ('雜支', 0), ('講師費', 0))
    c.act('reference_save_many', project_id=pid, kind='subject', values=[x[0] for x in subjects])
    for subject, amount in subjects:
        c.act('budget_save', data=dict(project_id=pid, source='補助款', owner='丙單位', subject=subject, category='業務費', initial=amount))
    undated = create_test_batch(pid, '', '191 待核銷')
    def spend(subject, amount, **kw):
        return c.act('expense_save', data=dict(project_id=pid, batch_id=undated, source='補助款', owner='丙單位', subject=subject, category='業務費', amount=amount), **kw)
    def spend_err(subject, amount):
        return c.err('expense_save', data=dict(project_id=pid, batch_id=undated, source='補助款', owner='丙單位', subject=subject, category='業務費', amount=amount))
    spend('膳費', 14400); spend('出席費', 12000); spend('雜支', 15157)
    combo_key = json.dumps(['丙單位', '補助款', '業務費'], ensure_ascii=False, separators=(',', ':'))
    room = lambda: c.data()['cap_rooms'][str(pid)]['combo'][combo_key]['base']
    R.check('#191 情境：同組可用 13,189（印刷費 36,900＋講座鐘點費 17,846－超支 41,557）', room() == 13189, room())
    T = dict(project_id=pid, status='planned', date='2026/05/01', source='補助款', from_owner='丙單位', from_category='業務費', to_owner='丙單位', to_category='業務費')
    count = lambda: len([x for x in c.data()['transfers'] if x['project_id'] == pid])
    R.expect_error('#191 先撥後花（講師費未超支）：規劃 13,190 被擋', c.err('transfer_save', data=dict(T, from_subject='印刷費', to_subject='講師費', amount=13190)))
    R.expect_error('#191 補膳費超支 14,400＋先撥 13,189：規劃 27,590 被擋', c.err('transfer_save', data=dict(T, from_subject='印刷費', to_subject='膳費', amount=27590)))
    R.check('#191 被擋後沒有新增流用', count() == 0, count())
    res = c.act('transfer_save', data=dict(T, from_subject='印刷費', to_subject='膳費', amount=27589))
    R.check('#191 規劃 印刷費→膳費 27,589 可儲存', res.get('ok'), res)
    meal_plan = max(x['id'] for x in c.data()['transfers'] if x['project_id'] == pid)
    R.check('#191 組只保留超出超支的 13,189，同組可用變 0', room() == 0, room())
    res = c.act('transfer_save', data=dict(T, from_subject='講座鐘點費', to_subject='出席費', amount=12000))
    R.check('#191 組可用 0 時，純補超支的規劃（講座鐘點費→出席費 12,000）仍可儲存', res.get('ok') and room() == 0, (res, room()))
    msg = spend_err('雜支', 1)
    R.expect_error('#191 組可用 0：核銷雜支 1 元被擋', msg)
    R.check('#191 擋下訊息只列需保留的金額並註明補超支部分', msg is not None and '印刷費 → 丙單位／業務費／膳費 13,189 元（另 14,400 元補已超支，不需保留）' in msg and '出席費' not in msg, msg)
    R.expect_error('#191 核銷膳費 13,190 元被擋（超過先撥給膳費的 13,189）', spend_err('膳費', 13190))
    res = spend('膳費', 13189)
    R.check('#191 核銷膳費 13,189 元可儲存（使用先撥給膳費的錢）', res.get('ok') and room() == 0, (res, room()))
    expense_id = res.get('id')
    res = c.act('expense_save', data=dict(id=expense_id, project_id=pid, batch_id=undated, source='補助款', owner='丙單位', subject='膳費', category='業務費', amount=10000))
    R.check('#191 編輯膳費核銷 13,189→10,000 可儲存，組可用 0（多出的 3,189 回到膳費的保留）', res.get('ok') and room() == 0, (res, room()))
    res = c.act('transfer_save', data=dict(T, id=meal_plan, status='executed', from_subject='印刷費', to_subject='膳費', amount=27589))
    m = item(pid, '丙單位', '膳費'); p = item(pid, '丙單位', '印刷費')
    R.check('#191 規劃 印刷費→膳費 轉為已流用可儲存，膳費預算 27,589、印刷費可用 9,311', res.get('ok') and m['budget'] == 27589 and p['available_balance'] == 9311, (res, m['budget'], p['available_balance']))
    R.check('#191 轉為已流用後不再保留：膳費尚未花用的 3,189 回到同組可用', room() == 3189, room())

    R.sec('S191 先撥後花仍受保護（第 98 項回歸）')
    pid = mkproject('P-191B', total=1000000)
    c.act('reference_save_many', project_id=pid, kind='owner', values=['甲組'])
    c.act('reference_save_many', project_id=pid, kind='subject', values=['雜支', '講師費', '印刷費'])
    for subject, amount in (('雜支', 10000), ('講師費', 0), ('印刷費', 0)):
        c.act('budget_save', data=dict(project_id=pid, source='補助款', owner='甲組', subject=subject, category='業務費', initial=amount))
    res = c.act('transfer_save', data=dict(project_id=pid, status='planned', date='2026/05/01', source='補助款', from_owner='甲組', from_subject='雜支', from_category='業務費', to_owner='甲組', to_subject='講師費', to_category='業務費', amount=10000))
    batch = create_test_batch(pid, '', '191B 待核銷')
    E = dict(project_id=pid, batch_id=batch, source='補助款', owner='甲組', category='業務費')
    R.expect_error('#191 規劃撥給講師費 10,000 後，核銷印刷費 1 元被擋', c.err('expense_save', data=dict(E, subject='印刷費', amount=1)), '如需動用，請先調整相關規劃')
    R.expect_error('#191 核銷講師費 10,001 被擋', c.err('expense_save', data=dict(E, subject='講師費', amount=10001)))
    res = c.act('expense_save', data=dict(E, subject='講師費', amount=10000))
    R.check('#191 流用仍在規劃中時，核銷講師費 10,000 可儲存（使用先撥的錢）', res.get('ok'), res)


def check_192():
    R.sec('S192 匯出明細加批次說明、依登錄日期與批次說明排序；可用餘額不再顯示文字（第 192 項）')
    pid = mkproject('P-192', total=1000000)
    c.act('reference_save_many', project_id=pid, kind='owner', values=['丙單位'])
    budget = (('印刷費', 36900), ('講座鐘點費', 17846), ('膳費', 0), ('出席費', 0))
    c.act('reference_save_many', project_id=pid, kind='subject', values=[x[0] for x in budget])
    for subject, amount in budget:
        c.act('budget_save', data=dict(project_id=pid, source='補助款', owner='丙單位', subject=subject, category='業務費', initial=amount))
    b_late = create_test_batch(pid, '2026/03/01', '乙批'); b_early_name = create_test_batch(pid, '2026/03/01', '甲批')
    b_first = create_test_batch(pid, '2026/02/01', '丙批'); b_none = create_test_batch(pid, '', '待送')
    E = dict(project_id=pid, source='補助款', owner='丙單位', category='業務費', voucher_date='2026/01/15')
    for batch, subject, amount in ((b_late, '講座鐘點費', 200), (b_early_name, '印刷費', 300), (b_first, '印刷費', 100), (b_none, '膳費', 14400), (b_none, '出席費', 12000)):
        res = c.act('expense_save', data=dict(E, batch_id=batch, subject=subject, amount=amount))
        assert res.get('ok'), (subject, res)
    c.act('transfer_save', data=dict(project_id=pid, status='planned', date='2026/05/01', source='補助款', from_owner='丙單位', from_subject='講座鐘點費', from_category='業務費', to_owner='丙單位', to_subject='膳費', to_category='業務費', amount=14400))
    sheets = xlsx_sheets(c.get('/api/export-data', project_id=pid, scope='all', owner=['丙單位'], format='xlsx')[2])
    rec = xlsx_sheets(c.get('/api/export-data', project_id=pid, scope='all', owner=['丙單位'], format='xlsx', report_type='reconciliation')[2])
    def table(book, name): return [list(r) for r in book[name].iter_rows(values_only=True)]
    def between(h): return '批次說明' in h and h.index('批次說明') == h.index('經費屬性') + 1 and h.index('預算科目') == h.index('批次說明') + 1
    heads = {f'{kind}{name}': table(book, name)[0] for kind, book in (('一般', sheets), ('對帳', rec)) for name in ('核銷彙總', '丙單位_核銷')}
    R.check('#192 一般／對帳的核銷彙總與單位核銷表：批次說明在經費屬性後、預算科目前', all(between(h) for h in heads.values()), heads)
    detail = table(sheets, '核銷彙總'); h = detail[0]
    got = [(r[h.index('登錄日期')], r[h.index('批次說明')], r[h.index('核銷金額')]) for r in detail[1:]]
    want = [('2026/02/01', '丙批', 100), ('2026/03/01', '乙批', 200), ('2026/03/01', '甲批', 300), ('', '待送', 14400), ('', '待送', 12000)]
    R.check('#192 排序：登錄日期由舊到新，同日依批次說明，未填登錄日期排最後', got == want, got)
    unit = table(sheets, '丙單位_核銷'); uh = unit[0]
    R.check('#192 單位核銷表同樣排序並帶批次說明', [(r[uh.index('批次說明')], r[uh.index('核銷金額')]) for r in unit[1:]] == [(x[1], x[2]) for x in want], unit[1:])
    budget_rows = table(sheets, '丙單位_經費'); budget_rows = budget_rows[:next((i for i, r in enumerate(budget_rows) if not any(v not in (None, '') for v in r)), len(budget_rows))]; bh = budget_rows[0]; col = bh.index('可用餘額')
    print_row = next(r for r in budget_rows if r[bh.index('預算科目')] == '印刷費')
    R.check('#192 印刷費可用餘額顯示科目自己的數字 36,500（不再顯示文字）', print_row[col] == 36500, print_row)
    R.check('#192 可用餘額欄全為數字', all(isinstance(r[col], (int, float)) for r in budget_rows[1:]), [r[col] for r in budget_rows[1:]])
    subtotal = next(r for r in budget_rows if str(r[0]).startswith('小計（'))
    combo = c.data()['cap_rooms'][str(pid)]['combo'][json.dumps(['丙單位', '補助款', '業務費'], ensure_ascii=False, separators=(',', ':'))]['base']
    R.check('#192 小計可用＝系統實際同組可用 27,746（補膳費超支的規劃 14,400 不重複扣；改前為 13,346）', subtotal[col] == 27746 == combo, (subtotal[col], combo))
    R.check('#192 匯入格式範本 CSV 欄位順序不變', c.get('/api/expense-template.csv')[2].decode('utf-8-sig').splitlines()[0] == '登錄日期,憑證日期,經費類別,單位,經費屬性,預算科目,核銷金額,批次說明,付款對象,分配金額,備註')


def check_195():
    R.sec('S195 匯出總表屬性／類別小計、流用紀錄狀態在第一欄、餘額說明改表格下方列點（第 195 項）')
    pid = mkproject('P-195', total=200000)
    for kind, values in (('source', ['補助款', '自籌款']), ('owner', ['甲組', '乙組']), ('category', ['業務費', '設備費']), ('subject', ['印刷費', '膳費', '電腦設備', '國內旅費'])):
        missing = [v for v in values if v not in c.data()['options'][str(pid)].get(kind, [])]
        if missing: c.act('reference_save_many', project_id=pid, kind=kind, values=missing)
    for source, owner, category, subject, amount in (('補助款', '甲組', '業務費', '印刷費', 50000), ('補助款', '乙組', '業務費', '印刷費', 10000), ('補助款', '甲組', '業務費', '膳費', 20000), ('補助款', '乙組', '設備費', '電腦設備', 60000), ('自籌款', '甲組', '業務費', '國內旅費', 30000)):
        c.act('budget_save', data=dict(project_id=pid, source=source, owner=owner, category=category, subject=subject, initial=amount))
    dated = create_test_batch(pid, '2026/03/01', '三月'); undated = create_test_batch(pid, '', '待送')
    for batch, source, owner, category, subject, amount in ((dated, '補助款', '甲組', '業務費', '印刷費', 10000), (dated, '補助款', '乙組', '設備費', '電腦設備', 45000), (dated, '自籌款', '甲組', '業務費', '國內旅費', 8000), (undated, '補助款', '甲組', '業務費', '膳費', 6400)):
        res = c.act('expense_save', data=dict(project_id=pid, batch_id=batch, source=source, owner=owner, category=category, subject=subject, amount=amount, voucher_date='2026/02/01'))
        assert res.get('ok'), (subject, res)
    c.act('transfer_save', data=dict(project_id=pid, status='planned', note='待核准'))
    def get_book(report_type='general'):
        return xlsx_sheets(c.get('/api/export-data', project_id=pid, scope='all', owner=['甲組'], format='xlsx', report_type=report_type)[2])
    def split(rows):
        rows = [list(r) for r in rows]; cut = next((i for i, r in enumerate(rows) if not any(v not in (None, '') for v in r)), len(rows))
        return rows[:cut], [r[0] for r in rows[cut:] if r and r[0]]
    gen, rec = get_book(), get_book('reconciliation')
    total, total_notes = split(gen['專案經費總表'].iter_rows(values_only=True)); h = total[0]
    labels = [tuple(v or '' for v in r[:3]) for r in total[1:]]
    want_labels = [('自籌款', '業務費', '國內旅費'), ('自籌款', '業務費', '屬性小計'), ('自籌款', '', '類別小計'), ('補助款', '業務費', '印刷費'), ('補助款', '業務費', '膳費'), ('補助款', '業務費', '屬性小計'), ('補助款', '設備費', '電腦設備'), ('補助款', '設備費', '屬性小計'), ('補助款', '', '類別小計'), ('專案合計', '', '')]
    R.check('#195 一般報表總表：每個屬性後有屬性小計、每個類別後有類別小計，最後專案合計', labels == want_labels, labels)
    cols = [h.index(x) for x in ('流用後預算', '已核銷', '待核銷', '帳面餘額', '可用餘額')]
    business = next(r for r in total[1:] if r[0] == '補助款' and r[1] == '業務費' and r[2] == '屬性小計')
    source_sub = next(r for r in total[1:] if r[0] == '補助款' and r[2] == '類別小計')
    rate = h.index('預估執行率（%）')
    R.check('#195 補助款／業務費屬性小計＝80,000／10,000／6,400／63,600／63,600，執行率 20.5', [business[i] for i in cols] == [80000, 10000, 6400, 63600, 63600] and abs(business[rate] - 20.5) < 0.001, business)
    R.check('#195 補助款類別小計＝140,000／55,000／6,400／78,600／78,600，執行率 43.86', [source_sub[i] for i in cols] == [140000, 55000, 6400, 78600, 78600] and abs(source_sub[rate] - 43.86) < 0.001, source_sub)
    grand = total[-1]
    R.check('#195 專案合計不受小計影響＝170,000／63,000／6,400', [grand[i] for i in cols[:3]] == [170000, 63000, 6400], grand)
    R.check('#195 一般報表沒有「餘額說明」工作表', '餘額說明' not in gen and '餘額說明' not in rec, (list(gen), list(rec)))
    R.check('#195 一般總表下方列點：帳面餘額、可用餘額', total_notes == ['・帳面餘額：流用後預算扣除已核銷與待核銷後的金額。', '・可用餘額：帳面餘額再扣除規劃中的流出；已有規劃流用補足的超支不再算負數。'], total_notes)
    _, unit_notes = split(gen['甲組_經費'].iter_rows(values_only=True))
    R.check('#195 一般單位表下方列點多一點「小計列的可用餘額」', len(unit_notes) == 3 and unit_notes[2].startswith('・小計列的可用餘額：'), unit_notes)
    rec_total, rec_notes = split(rec['專案經費總表'].iter_rows(values_only=True)); _, rec_unit_notes = split(rec['甲組_經費'].iter_rows(values_only=True))
    rec_business = next(r for r in rec_total[1:] if r[0] == '補助款' and r[1] == '業務費' and r[2] == '屬性小計'); rh = rec_total[0]
    R.check('#195 對帳報表總表也有小計，業務費屬性小計對帳餘額＝70,000（不扣待核銷）', [tuple(v or '' for v in r[:3]) for r in rec_total[1:]] == want_labels and rec_business[rh.index('對帳餘額')] == 70000, rec_business)
    R.check('#195 對帳報表總表與單位表下方只寫對帳餘額', rec_notes == rec_unit_notes == ['・對帳餘額：流用後預算扣除已核銷，不扣待核銷。'], (rec_notes, rec_unit_notes))
    transfer = [list(r) for r in gen['流用紀錄'].iter_rows(values_only=True)]
    R.check('#195 一般報表流用紀錄第一欄為狀態', transfer[0][:2] == ['狀態', '流用日期'] and transfer[1][0] == '規劃中', transfer[:2])
    unit_transfer = [list(r) for r in gen['甲組_流用紀錄'].iter_rows(values_only=True)]
    R.check('#195 單位流用紀錄第一欄為狀態', unit_transfer[0][0] == '狀態', unit_transfer[:1])
    rec_transfer = [list(r) for r in rec['流用紀錄'].iter_rows(values_only=True)]
    R.check('#195 對帳報表流用紀錄沒有狀態欄，第一欄為流用日期', rec_transfer[0][0] == '流用日期' and '狀態' not in rec_transfer[0], rec_transfer[:1])
    md = c.get('/api/export-data', project_id=pid, scope='all', owner=['甲組'], format='md')[2].decode('utf-8-sig')
    section = md[md.index('## 專案經費總表'):md.index('## 核銷彙總')]
    R.check('#195 Markdown 總表含小計列，表格下方接列點', '| 屬性小計 |' in section and '| 類別小計 |' in section and '\n- 帳面餘額：流用後預算扣除已核銷與待核銷後的金額。\n- 可用餘額：帳面餘額再扣除規劃中的流出；已有規劃流用補足的超支不再算負數。' in section, section[-400:])
    st, _, pdf = c.get('/api/export-data', project_id=pid, scope='all', owner=['甲組'], format='pdf')
    R.check('#195 PDF 匯出成功', st == 200 and pdf[:4] == b'%PDF', st)


def check_196():
    R.sec('S196 可用餘額不重複扣補超支的規劃流用（第 196 項）')
    pid = mkproject('P-196', total=100000)
    c.act('reference_save_many', project_id=pid, kind='owner', values=['甲組', '乙組', '丙組'])
    c.act('reference_save_many', project_id=pid, kind='subject', values=['印刷費', '膳費', '雜支'])
    for owner, subject, amount in (('甲組', '印刷費', 30000), ('甲組', '膳費', 0), ('乙組', '膳費', 0), ('乙組', '雜支', 5000), ('丙組', '膳費', 0), ('丙組', '雜支', 5000)):
        c.act('budget_save', data=dict(project_id=pid, source='補助款', owner=owner, subject=subject, category='業務費', initial=amount))
    undated = create_test_batch(pid, '', '196 待核銷'); dated = create_test_batch(pid, '2026/03/01', '196 已送')
    for batch, owner, amount in ((undated, '甲組', 10000), (undated, '乙組', 3000), (dated, '丙組', 2000)):
        data = dict(project_id=pid, batch_id=batch, source='補助款', owner=owner, subject='膳費', category='業務費', amount=amount, voucher_date='2026/02/01')
        res = c.act('expense_save', data=data)
        if res.get('confirmation_required'): res = c.act('expense_save', data=data, overspend_confirmed=True)
        assert res.get('ok') and not res.get('confirmation_required'), (owner, res)
    T = dict(project_id=pid, status='planned', date='2026/05/01', source='補助款', from_owner='甲組', from_subject='印刷費', from_category='業務費', to_category='業務費')
    for to_owner, to_subject, amount in (('甲組', '膳費', 12000), ('乙組', '膳費', 3000), ('乙組', '雜支', 1000), ('丙組', '膳費', 2000)):
        res = c.act('transfer_save', data=dict(T, to_owner=to_owner, to_subject=to_subject, amount=amount))
        assert res.get('ok'), (to_owner, to_subject, res)
    got = {(b['owner'], b['subject']): (b['balance'], b['available_balance'], b['covered_in'], b['covered_cross']) for b in budgets(pid)}
    R.check('#196 流出端印刷費：帳面 30,000、規劃流出 18,000，可用 12,000（不變）', got[('甲組', '印刷費')] == (30000, 12000, 0, 0), got[('甲組', '印刷費')])
    R.check('#196 同單位補超支：甲組膳費帳面 −10,000，規劃流入 12,000 補到 0', got[('甲組', '膳費')] == (-10000, 0, 10000, 0), got[('甲組', '膳費')])
    R.check('#196 跨單位補日期未填齊核銷：乙組膳費帳面 −3,000 補到 0', got[('乙組', '膳費')] == (-3000, 0, 3000, 3000), got[('乙組', '膳費')])
    R.check('#196 流入科目未超支（乙組雜支）不加回，可用 5,000', got[('乙組', '雜支')] == (5000, 5000, 0, 0), got[('乙組', '雜支')])
    R.check('#196 跨單位但超支來自日期已填核銷（丙組膳費）不加回，可用仍 −2,000', got[('丙組', '膳費')] == (-2000, -2000, 0, 0), got[('丙組', '膳費')])
    total_available = sum(v[1] for v in got.values())
    R.check('#196 科目可用合計 20,000＝帳面 25,000－真正預留 5,000（改前 7,000）', total_available == 20000, total_available)
    R.expect_error('#196 補到 0 的甲組膳費仍不能流出 1 元', c.err('transfer_save', data=dict(T, from_subject='膳費', to_owner='甲組', to_subject='印刷費', amount=1)))
    book = xlsx_sheets(c.get('/api/export-data', project_id=pid, scope='all', owner=['甲組', '乙組', '丙組'], format='xlsx')[2])
    def table(name):
        rows = [list(r) for r in book[name].iter_rows(values_only=True)]
        return rows[:next((i for i, r in enumerate(rows) if not any(v not in (None, '') for v in r)), len(rows))]
    total = table('專案經費總表'); h = total[0]; col = h.index('可用餘額')
    grand = total[-1]; attr = next(r for r in total[1:] if r[2] == '屬性小計')
    R.check('#196 匯出專案合計可用 20,000、屬性小計 20,000', grand[0] == '專案合計' and grand[col] == 20000 and attr[col] == 20000, (grand, attr))
    meal = next(r for r in total[1:] if r[2] == '膳費')
    R.check('#196 匯出總表膳費列可用＝三單位合計 −2,000', meal[col] == -2000, meal)
    def unit(owner):
        rows = table(f'{owner}_經費'); uh = rows[0]; c2 = uh.index('可用餘額')
        return next(r[c2] for r in rows if str(r[0]).startswith('小計（')), next(r[c2] for r in rows if r[0] == '單位合計')
    R.check('#196 乙組單位表小計與單位合計＝5,000（加回跨單位補超支 3,000）', unit('乙組') == (5000, 5000), unit('乙組'))
    R.check('#200① 甲組單位表單位合計＝各科目可用加總 12,000（印刷費 12,000＋膳費 0），與小計列及系統實際准許額度一致（改前 14,000 未扣同單位先撥保留 2,000）', unit('甲組') == (12000, 12000), unit('甲組'))
    R.check('#196 丙組單位表小計＝3,000（日期已填，不加回）', unit('丙組')[0] == 3000, unit('丙組'))
    R.check('#196 控管額度檢查規則不變：丙組待核銷 5,001 元被擋（3,000＋規劃支應 2,000）', c.err('expense_save', data=dict(project_id=pid, batch_id=undated, source='補助款', owner='丙組', subject='雜支', category='業務費', amount=5001)) is not None)


def check_193():
    R.sec('S193 流用可流出改由後端試算（第 193 項）')
    pid = mkproject('P-193', total=1000000)
    c.act('reference_save_many', project_id=pid, kind='owner', values=['丙單位', '乙組'])
    subjects = (('印刷費', 36900), ('講座鐘點費', 17846), ('膳費', 0), ('出席費', 0), ('雜支', 0), ('講師費', 0))
    c.act('reference_save_many', project_id=pid, kind='subject', values=[x[0] for x in subjects])
    for subject, amount in subjects:
        c.act('budget_save', data=dict(project_id=pid, source='補助款', owner='丙單位', subject=subject, category='業務費', initial=amount))
    c.act('budget_save', data=dict(project_id=pid, source='補助款', owner='乙組', subject='印刷費', category='業務費', initial=50000))
    undated = create_test_batch(pid, '', '193 待核銷')
    for subject, amount in (('膳費', 14400), ('出席費', 12000), ('雜支', 15157)):
        c.act('expense_save', data=dict(project_id=pid, batch_id=undated, source='補助款', owner='丙單位', subject=subject, category='業務費', amount=amount))
    T = dict(project_id=pid, status='planned', date='2026/05/01', source='補助款', from_owner='丙單位', from_category='業務費', to_owner='丙單位', to_category='業務費')
    def snapshot():
        d = c.data(); return ([x for x in d['transfers'] if x['project_id'] == pid], [x for x in d['budgets'] if x['project_id'] == pid], d['auto_backup'])
    before = snapshot()
    cases = (
        ('規劃中 同單位補超支 印刷費→膳費', dict(T, from_subject='印刷費', to_subject='膳費'), 27589, '＝ 補膳費超支 14,400 ＋ 丙單位業務費剩下可自由用的 13,189'),
        ('規劃中 同單位先撥後花 印刷費→講師費', dict(T, from_subject='印刷費', to_subject='講師費'), 13189, '丙單位業務費剩下可自由用的錢只有 13,189（講師費沒有超支）'),
        ('規劃中 跨單位 印刷費→乙組', dict(T, from_subject='印刷費', to_owner='乙組', to_subject='印刷費'), 13189, None),
        ('已流用 同單位 講座鐘點費→雜支（上限＝科目自己的可用）', dict(T, status='executed', from_subject='講座鐘點費', to_subject='雜支'), 17846, ''),
    )
    results = {name: c.act('transfer_limit', data=dict(data, amount=1)) for name, data, _, _ in cases}
    R.check('#193 試算不寫資料：流用、預算、自動備份都沒變', snapshot() == before)
    for name, data, want, reason in cases:
        got = results[name]
        R.check(f'#193 {name}：最多 {want:,}、最少 1', (got.get('max'), got.get('min')) == (want, 1) and (reason is None or got.get('reason') == reason), got)
        msg = c.err('transfer_save', data=dict(data, amount=want + 1))
        R.check(f'#193 {name}：{want + 1:,} 被擋，訊息寫同一個最多 {want:,}', msg is not None and f'不能流出：最多 {want:,} 元，請改小金額' in msg and (not reason or reason.lstrip('＝ ') in msg), msg)
        res = c.act('transfer_save', data=dict(data, amount=want), confirm_missing_budget_item=True)
        R.check(f'#193 {name}：{want:,} 可儲存', res.get('ok') and not res.get('confirmation_required'), res)
        tid = max(x['id'] for x in c.data()['transfers'] if x['project_id'] == pid)
        c.act('transfer_bulk_delete', project_id=pid, ids=[tid])
    bad = c.act('transfer_limit', data=dict(T, from_subject='印刷費', to_subject='印刷費', amount=1))
    R.check('#193 欄位本身有誤時試算回報原因、不給數字', bad.get('max') is None and '不可為同一項目' in (bad.get('message') or ''), bad)

    R.sec('S193 整組已為負數時前後端一致（第 193 項驗證）')
    pid = mkproject('P-193N', total=1000000)
    c.act('reference_save_many', project_id=pid, kind='owner', values=['甲組'])
    c.act('reference_save_many', project_id=pid, kind='subject', values=['印刷費', '雜支'])
    for subject, amount in (('印刷費', 1000), ('雜支', 500)):
        c.act('budget_save', data=dict(project_id=pid, source='補助款', owner='甲組', subject=subject, category='業務費', initial=amount))
    batch = create_test_batch(pid, '', '193N 待核銷')
    c.act('expense_save', data=dict(project_id=pid, batch_id=batch, source='補助款', owner='甲組', subject='印刷費', category='業務費', amount=1000))
    db = sqlite3.connect(srv.db)
    try:
        db.execute("UPDATE budget_items SET initial=100 WHERE project_id=? AND subject='印刷費'", (pid,)); db.commit()
    finally:
        db.close()
    data = dict(project_id=pid, status='planned', date='2026/05/01', source='補助款', from_owner='甲組', from_subject='雜支', from_category='業務費', to_owner='甲組', to_category='業務費', to_subject='印刷費')
    got = c.act('transfer_limit', data=dict(data, amount=1))
    saved = c.err('transfer_save', data=dict(data, amount=1))
    R.check('#193 舊資料造成整組為負（印刷費預算被改小）：試算最多與實際儲存結果一致', (got.get('max') == 0) == (saved is not None), (got, saved))


def budgets(pid): return [b for b in c.data()['budgets'] if b['project_id'] == pid]
def item(pid, owner, subject, source='補助款', category='業務費'):
    return next(b for b in budgets(pid) if (b['owner'], b['subject'], b['source'], b['category']) == (owner, subject, source, category))


def import_budget(pid, f, **extra):
    pv = c.post('/api/preview', {'project_id': pid, 'files': [f]})
    if pv['errors']: return pv, None
    res = c.act('import_budget', project_id=pid, rows=pv['rows'], filenames=pv['filenames'], confirm_new_options=True, **extra)
    return pv, res


def oracle_check(pid, label):
    """Recompute every budget line from raw records and compare with the system's totals."""
    d = c.data()
    exps = [e for e in d['expenses'] if e['project_id'] == pid]
    trs = [t for t in d['transfers'] if t['project_id'] == pid]
    bad = []
    for b in [b for b in d['budgets'] if b['project_id'] == pid]:
        inc = sum(t['amount'] for t in trs if t['status'] == 'executed' and t['to_budget_item_id'] == b['id'])
        out = sum(t['amount'] for t in trs if t['status'] == 'executed' and t['from_budget_item_id'] == b['id'])
        res = sum(t['amount'] or 0 for t in trs if t['status'] == 'planned' and t['from_budget_item_id'] == b['id'])
        spent = sum(e['amount'] for e in exps if e['budget_item_id'] == b['id'] and not e['voided'])
        budget = b['initial'] + inc - out
        exp = dict(incoming=inc, outgoing=out, budget=budget, spent=spent, balance=budget - spent, reserved_out=res, available_balance=budget - spent - res)
        for k, v in exp.items():
            if round(b[k]) != round(v): bad.append((b['owner'], b['subject'], k, b[k], v))
    R.check(f'{label}: 預算明細計算與獨立重算一致', not bad, bad[:5])


PRE_181_REV = 'e18916f'  # last commit before #181 (budget codes)
PRE_182_REV = '952e1ee'  # last commit before #182 (PDF column widths)
PRE_163_REV = '308fc26'  # last commit before #163 (schema versioning)
PRE_205_REV = '4ec04bb'  # last commit before #205 (budget code shared per source + attribute + subject; schema v2)


def to_pre205_layout(db, version, with_code=True):
    """Turn a copy of a current database back into the pre-#205 layout: per-item budget_code, no budget_codes table."""
    if with_code:
        db.execute("ALTER TABLE budget_items ADD COLUMN budget_code TEXT NOT NULL DEFAULT ''")
        db.execute("""UPDATE budget_items SET budget_code=COALESCE((SELECT code FROM budget_codes bc WHERE bc.project_id=budget_items.project_id
            AND bc.funding_source_id=budget_items.funding_source_id AND bc.budget_attribute_id=budget_items.budget_attribute_id
            AND bc.budget_subject_id=budget_items.budget_subject_id),'')""")
    db.execute('DROP TRIGGER IF EXISTS budget_code_orphan_delete'); db.execute('DROP TRIGGER IF EXISTS budget_code_orphan_update')
    db.execute('DROP TABLE IF EXISTS budget_codes')
    db.execute(f'PRAGMA user_version={version}')


def load_head_app(rev):
    """Load src/app.py from a fixed git revision so outputs can be compared with the pre-change version."""
    import subprocess
    src = subprocess.run(['git', 'show', f'{rev}:src/app.py'], cwd=ROOT, capture_output=True, check=True).stdout
    path = RUN / f'app_{rev}_compare.py'; path.write_bytes(src)
    if str(ROOT/'src') not in sys.path: sys.path.insert(0, str(ROOT/'src'))
    # #205: the old app must run with its own ledger.py (the current one reads tables the old schema lacks).
    ledger_src = subprocess.run(['git', 'show', f'{rev}:src/ledger.py'], cwd=ROOT, capture_output=True)
    old_ledger = None
    if ledger_src.returncode == 0:
        ledger_path = RUN / f'ledger_{rev}_compare.py'; ledger_path.write_bytes(ledger_src.stdout)
        lspec = importlib.util.spec_from_file_location(f'compare_ledger_{rev}', ledger_path)
        old_ledger = importlib.util.module_from_spec(lspec); lspec.loader.exec_module(old_ledger)
    import ledger as current_ledger
    if old_ledger: sys.modules['ledger'] = old_ledger
    try:
        spec = importlib.util.spec_from_file_location(f'compare_app_{rev}', path)
        mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); return mod
    finally:
        sys.modules['ledger'] = current_ledger


EXPORT_SHARED_NOTE_189 = '同一單位、同一經費屬性的科目合計後，扣掉已核銷、待核銷和規劃流出剩下的錢。個別科目比這個多時，以小計列為準。'
EMAIL_BALANCE_NOTE_189 = '<p class="balance-note">帳面餘額＝預算扣掉已核銷和待核銷。單位可用額度＝帳面餘額再扣掉流到其他單位、還在規劃中的金額。</p>'


def rename_169(exported):
    """#169／#188 白話改名：舊版報表的「控管組」「公司帳餘額」用語換成現行文字後再逐欄比對；「餘額說明」整張以現行說明為準。"""
    def fix(v):
        if isinstance(v, str):
            return v.replace('控管組小計（', '小計（').replace('與同控管組共用，見小計', '共用額度，見小計').replace('科目公司帳餘額', '對帳餘額').replace('公司帳餘額', '對帳餘額')
        return v
    project, sheets = exported
    out = []
    for sheet in sheets:
        sheet = list(sheet); name, rows = sheet[0], sheet[2]
        if name == '餘額說明' and any('控管組' in str(v) or '圈存' in str(v) or '公司帳' in str(v) or '同單位同屬性預算' in str(v) for r in rows for v in r):
            rows = [['帳面餘額', '流用後預算扣除已核銷與待核銷後的金額。'], ['對帳餘額', '流用後預算扣除已核銷，不扣待核銷。'], ['共用可用', EXPORT_SHARED_NOTE_189]]
        sheet[2] = type(sheet[2])(type(r)(fix(v) for v in r) for r in rows)
        out.append(tuple(sheet))
    return project, out

def undo_200(exported, rename=True):
    """#200：執行率欄改名（預估執行率（%）／真實執行率（%））、預算 0 有支出標「超支」、專案合計執行率改除以流用後預算、單位合計可用改為各科目可用加總。
    欄名換回舊名、「超支」視同「—」，兩個刻意改變的格子遮蔽後再逐欄比對；舊版輸出以 rename=False 只做遮蔽。"""
    names = {'預估執行率（%）': '執行率（含待核銷）（%）', '真實執行率（%）': '執行率（%）'}
    project, sheets = exported; out = []
    for name, headers, rows in sheets:
        headers = [names.get(h, h) for h in headers] if rename else list(headers); rows = [list(r) for r in rows]
        rate = next((i for i, h in enumerate(headers) if h in names.values()), -1); avail = headers.index('可用餘額') if '可用餘額' in headers else -1
        for r in rows:
            if rate >= 0 and r[rate] == '超支': r[rate] = '—'
            if rate >= 0 and '專案合計' in r: r[rate] = None
            if avail >= 0 and '單位合計' in r: r[avail] = None
        out.append((name, headers, rows))
    return project, out

def undo_195(exported, drop_notes_sheet=False):
    """#195: overall sheet gains 屬性小計／類別小計 rows, 流用紀錄 moves 狀態 to the first column, 餘額說明 sheet is gone. Undo those to compare the rest."""
    project, sheets = exported; out = []
    for name, headers, rows in sheets:
        if drop_notes_sheet and name == '餘額說明': continue
        headers = list(headers); rows = [list(r) for r in rows]
        if name == '專案經費總表':
            label = headers.index('預算科目'); rows = [r for r in rows if r[label] not in ('屬性小計', '類別小計')]
        if headers and headers[0] == '狀態' and '流用日期' in headers:
            headers = headers[1:] + headers[:1]; rows = [r[1:] + r[:1] for r in rows]
        out.append((name, headers, rows))
    return project, out

def same_except_192(new, old):
    """#192: detail sheets gain 批次說明 and a new row order; a subject's 可用餘額 shows its own figure instead of 共用額度，見小計. Everything else must match."""
    (np, ns), (op, os_) = new, old
    if np != op or [x[0] for x in ns] != [x[0] for x in os_]: return False
    for (name, nh, nr), (_, oh, orows) in zip(ns, os_):
        nr = [list(r) for r in nr]; nh = list(nh)
        if '批次說明' in nh:
            i = nh.index('批次說明'); nh.pop(i); [r.pop(i) for r in nr]
            if nh != list(oh) or sorted(map(repr, nr)) != sorted(map(repr, (list(r) for r in orows))): return False
            continue
        if nh != list(oh) or len(nr) != len(orows): return False
        for a, b in zip(nr, orows):
            if [x if y != '共用額度，見小計' else y for x, y in zip(a, b)] != list(b): return False
    return True

def check_181(main_pid):
    R.sec('S181 預算編號')
    new_app = MIGRATION_TEST_APP; saved_db_path = new_app.DB_PATH
    pid = mkproject('P-181', total=10000)
    c.act('reference_save_many', project_id=pid, kind='owner', values=['甲組', '乙組'])
    c.act('reference_save_many', project_id=pid, kind='subject', values=['印刷費', '雜支', '郵資', '工讀費'])
    def save(owner, subject, initial, code, category='業務費', **kw):
        return c.act('budget_save', data=dict(project_id=pid, source='補助款', owner=owner, subject=subject, category=category, initial=initial, budget_code=code, **kw))
    save('甲組', '印刷費', 1000, '  TJ2-B  ')
    save('乙組', '印刷費', 1000, '')
    save('甲組', '雜支', 500, '')
    save('乙組', '雜支', 400, '')
    save('甲組', '郵資', 100, 'TJ2-Z')
    save('甲組', '工讀費', 200, 'TJ2-C', category='人事費')
    codes = lambda: {(b['owner'], b['subject']): b['budget_code'] for b in budgets(pid)}
    R.check('#181 表單：編號去除前後空白後儲存', codes()[('甲組', '印刷費')] == 'TJ2-B', codes())
    R.check('#205 同科目其他單位共用編號（乙組印刷費未填也顯示 TJ2-B）', codes()[('乙組', '印刷費')] == 'TJ2-B', codes())
    R.expect_error('#181 表單：編號超過 50 字被拒', c.err('budget_save', data=dict(project_id=pid, source='補助款', owner='乙組', subject='郵資', category='業務費', initial=1, budget_code='X'*51)), '50')
    unchanged = codes()
    R.expect_error('#205 表單：科目已有編號時送不同編號被拒', c.err('budget_save', data=dict(project_id=pid, source='補助款', owner='乙組', subject='郵資', category='業務費', initial=1, budget_code='OTHER')), '已設定編號')
    R.expect_error('#205 表單：編號已用於其他科目被拒（不分大小寫）', c.err('budget_save', data=dict(project_id=pid, id=item(pid, '乙組', '雜支')['id'], source='補助款', owner='乙組', subject='雜支', category='業務費', initial=400, budget_code='tj2-z')), '已用於 補助款／業務費／郵資')
    R.check('#205 表單被拒後資料不變（未新增明細、編號不變）', codes() == unchanged, codes())
    target = item(pid, '甲組', '雜支')
    save('甲組', '雜支', 500, 'TMP-1', id=target['id'])
    R.check('#205 表單：沒有編號的科目可在存檔時設定，各單位一起顯示', codes()[('甲組', '雜支')] == codes()[('乙組', '雜支')] == 'TMP-1', codes())
    save('甲組', '雜支', 500, '', id=target['id'])
    R.check('#205 表單：編號欄空白存檔不清除既有編號', codes()[('甲組', '雜支')] == 'TMP-1', codes())
    def code_save(subject, code, category='業務費'):
        return c.act('budget_code_save', data=dict(project_id=pid, source='補助款', category=category, subject=subject, budget_code=code))
    code_save('雜支', fullwidth('TMP-2'))
    R.check('#205 科目編號頁籤：修改後所有單位一起更新、全形轉半形', codes()[('甲組', '雜支')] == codes()[('乙組', '雜支')] == 'TMP-2', codes())
    R.expect_error('#205 科目編號頁籤：與其他科目重複被拒（不分大小寫）', c.err('budget_code_save', data=dict(project_id=pid, source='補助款', category='業務費', subject='雜支', budget_code='tj2-b')), '已用於 補助款／業務費／印刷費')
    R.expect_error('#205 科目編號頁籤：沒有預算明細的組合被拒', c.err('budget_code_save', data=dict(project_id=pid, source='補助款', category='人事費', subject='印刷費', budget_code='NEW-1')), '找不到')
    R.expect_error('#205 科目編號頁籤：超過 50 字被拒', c.err('budget_code_save', data=dict(project_id=pid, source='補助款', category='業務費', subject='雜支', budget_code='Y'*51)), '50')
    code_save('雜支', '')
    R.check('#205 科目編號頁籤：清空即取消編號', codes()[('甲組', '雜支')] == codes()[('乙組', '雜支')] == '', codes())
    # orphan cleanup: deleting the last budget item of a combination drops its code, so the code can be reused
    save('乙組', '工讀費', 50, 'ORPH-1', category='業務費')
    R.check('#205 新組合可在新增預算時一併設定編號', item(pid, '乙組', '工讀費')['budget_code'] == 'ORPH-1')
    c.act('budget_bulk_delete', project_id=pid, ids=[item(pid, '乙組', '工讀費')['id']])
    with closing_db(srv.db) as db: orphan = db.execute("SELECT COUNT(*) FROM budget_codes WHERE code='ORPH-1'").fetchone()[0]
    R.check('#205 刪除組合最後一筆預算明細：編號一併刪除', orphan == 0, orphan)
    code_save('雜支', 'ORPH-1'); code_save('雜支', '')
    R.check('#205 被刪除的編號可再分配給其他科目', codes()[('甲組', '雜支')] == '', codes())
    c.act('reference_save_many', project_id=pid, kind='subject', values=['臨時科目'])
    save('乙組', '臨時科目', 10, 'OPT-1')
    opt = next(o for o in c.data()['optionRows'] if o['project_id'] == pid and o['kind'] == 'subject' and o['value'] == '臨時科目')
    c.act('reference_bulk_delete', project_id=pid, ids=[opt['id']])
    with closing_db(srv.db) as db: orphan = db.execute("SELECT COUNT(*) FROM budget_codes WHERE code='OPT-1'").fetchone()[0]
    R.check('#205 刪除科目選項（連帶刪除預算明細）：編號一併刪除', orphan == 0 and '臨時科目' not in {b['subject'] for b in budgets(pid)}, orphan)
    sub = next(o for o in c.data()['optionRows'] if o['project_id'] == pid and o['kind'] == 'subject' and o['value'] == '郵資')
    c.act('reference_save', data=dict(project_id=pid, id=sub['id'], kind='subject', value='郵電費'))
    R.check('#205 科目選項改名：編號自動跟著', item(pid, '甲組', '郵電費')['budget_code'] == 'TJ2-Z', codes())
    c.act('reference_save', data=dict(project_id=pid, id=sub['id'], kind='subject', value='郵資'))
    R.check('#205 改回原名後資料與改名前相同', codes() == unchanged, codes())

    # executed transfers: same subject, two codes -> export splits rows, screen does not
    TR = lambda **kw: {**dict(project_id=pid, status='executed', date='2026/05/01', source='補助款', from_category='業務費', to_category='業務費', from_subject='印刷費', to_subject='雜支'), **kw}
    c.act('transfer_save', data=TR(from_owner='甲組', to_owner='甲組', amount=100))
    c.act('transfer_save', data=TR(from_owner='乙組', to_owner='乙組', amount=50))
    fr = json.loads(c.get('/api/flow-report', project_id=pid, date_from='2026/01/01', date_to='2026/12/31')[2])
    R.check('#181 畫面流用科目變更查詢不依編號拆列、不帶編號', sorted((r['subject'], r['change']) for r in fr['rows']) == [('印刷費', -150), ('雜支', 150)] and not any('budget_code' in r for r in fr['rows']), fr['rows'])
    st, _, b = c.get('/api/export', kind='flowchanges', project_id=pid, date_from='2026/01/01', date_to='2026/12/31')
    fsh = xlsx_sheets(b); frows = list(fsh['總表'].iter_rows(values_only=True))
    R.check('#181／#205 流用變更 Excel 總表：第一欄預算編號、同科目各單位共用一個編號不拆列、空白排最後',
            frows[0][0] == '預算編號' and [(r[0] or '', r[3], r[6]) for r in frows[1:-1]] == [('TJ2-B', '印刷費', -150), ('', '雜支', 150)], frows)
    R.check('#181 流用變更 Excel 合計列不變', (frows[-1][0] or '') == '' and frows[-1][1] == '合計' and frows[-1][6] == 0, frows[-1])
    R.check('#181 流用變更 Excel 類別表同步編號欄、流用紀錄不變', list(fsh['補助款'].iter_rows(values_only=True))[0][0] == '預算編號' and list(fsh['流用紀錄'].iter_rows(values_only=True))[0][0] != '預算編號', [list(fsh[n].iter_rows(values_only=True))[0] for n in fsh])

    # general / reconciliation exports
    def sheet_rows(report_type, fmt='xlsx'):
        st, _, b = c.get('/api/export-data', project_id=pid, scope='all', format=fmt, report_type=report_type, owner=['甲組', '乙組'])
        return b if fmt != 'xlsx' else {n: table_rows(ws) for n, ws in xlsx_sheets(b).items()}
    gen = sheet_rows('general'); rec = sheet_rows('reconciliation')
    expected_overall = [('TJ2-C', '工讀費'), ('TJ2-B', '印刷費'), ('TJ2-Z', '郵資'), ('', '雜支')]
    for label, sheets in (('一般', gen), ('對帳', rec)):
        ov = sheets['專案經費總表']
        R.check(f'#181／#195／#205 {label}報表總表：第一欄編號、依類別屬性分組（有小計）、組內依編號排序、同科目一列、空白最後', ov[0][0] == '預算編號' and [((r[0] or ''), r[3]) for r in ov[1:-1] if r[3] not in ('屬性小計', '類別小計')] == expected_overall and [r[3] for r in ov[1:-1] if r[3] in ('屬性小計', '類別小計')] == ['屬性小計', '屬性小計', '類別小計'], ov)
        R.check(f'#181 {label}報表總表：合計列不變（初始預算 3,200）', (ov[-1][0] or '') == '' and ov[-1][1] == '專案合計' and ov[-1][4] == 3200, ov[-1])
    g甲 = gen['甲組_經費']
    R.check('#181 一般報表單位表：控管組順序與小計位置不變、組內依編號排序、空白排組內最後',
            [((r[0] or ''), r[1], r[3] or '') for r in g甲[1:]] == [('TJ2-C', '補助款', '工讀費'), ('', '小計（甲組／補助款／人事費）', ''), ('TJ2-B', '補助款', '印刷費'), ('TJ2-Z', '補助款', '郵資'), ('', '補助款', '雜支'), ('', '小計（甲組／補助款／業務費）', ''), ('', '單位合計', '')], g甲)
    r甲 = rec['甲組_經費']
    R.check('#181 對帳報表單位表：整張依編號排序、空白最後', r甲[0][0] == '預算編號' and [((r[0] or ''), r[3]) for r in r甲[1:-1]] == [('TJ2-B', '印刷費'), ('TJ2-C', '工讀費'), ('TJ2-Z', '郵資'), ('', '雜支')] and r甲[-1][1] == '單位合計', r甲)
    md = sheet_rows('general', 'md').decode('utf-8-sig')
    R.check('#181 Markdown 匯出同步出現預算編號欄', '| 預算編號 |' in md and 'TJ2-B' in md, md[:300])

    # import: add / unchanged / shared code per source + attribute + subject (#205) / amount mismatch
    HB = '預算編號,經費類別,單位,經費屬性,預算科目,初始預算\n'
    def preview(name, text, mode='append'): return c.post('/api/preview', {'project_id': pid, 'mode': mode, 'files': [Client.file(name, text)]})
    def counts(v): return (v.get('added_count'), v.get('unchanged_count'), v.get('code_new_count'), v.get('code_changed_count'))
    def run_import(pv, mode='append'): return c.act('import_budget', project_id=pid, mode=mode, rows=pv['rows'], filenames=pv['filenames'], confirm_new_options=True)
    pv = preview('codes.csv', HB + 'TJ2-B2,補助款,甲組,業務費,印刷費,1000\n,補助款,甲組,業務費,雜支,500\nTJ2-B2,補助款,乙組,業務費,印刷費,1000\nTJ2-N,補助款,乙組,業務費,郵資,50\nTJ2-S,補助款,乙組,業務費,雜支,400\n')
    R.check('#205 匯入預覽：新增 1、不變 4；編號新設定 1 個科目、變更 2 個科目', not pv['errors'] and counts(pv) == (1, 4, 1, 2), (pv['errors'], counts(pv)))
    res = run_import(pv)
    after = {(b['owner'], b['subject']): (b['budget_code'], b['initial']) for b in budgets(pid)}
    R.check('#205 匯入：編號套用到同科目所有單位、空白不清除、新組合新增', counts(res) == (1, 4, 1, 2) and after[('甲組', '印刷費')] == after[('乙組', '印刷費')] == ('TJ2-B2', 1000) and after[('甲組', '雜支')] == ('TJ2-S', 500) and after[('甲組', '郵資')] == ('TJ2-N', 100) and after[('乙組', '郵資')] == ('TJ2-N', 50) and len(after) == 7, (res, after))
    snapshot = lambda: sorted((b['id'], b['owner'], b['subject'], b['category'], b['initial'], b['budget_code']) for b in budgets(pid))
    before = snapshot()
    pv = preview('conflict.csv', HB + 'X-1,補助款,甲組,業務費,印刷費,1000\nX-2,補助款,乙組,業務費,印刷費,1000\n')
    R.check('#205 匯入預覽：同科目各列編號不同 → 擋下並列出兩列', any('不一致' in e and 'conflict.csv 第 2 列' in e and 'conflict.csv 第 3 列' in e for e in pv['errors']), pv['errors'])
    R.expect_error('#205 匯入：同科目編號不一致整批擋下', c.err('import_budget', project_id=pid, mode='append', rows=pv['rows'], filenames=pv['filenames'], confirm_new_options=True), '不一致')
    pv = preview('used.csv', HB + 'tj2-c,補助款,甲組,業務費,雜支,500\n')
    R.check('#205 匯入預覽：編號已用於系統中其他科目（不分大小寫）', any('used.csv 第 2 列' in e and '已用於 補助款／人事費／工讀費' in e for e in pv['errors']), pv['errors'])
    pv = preview('dup.csv', HB + 'Q-1,補助款,甲組,業務費,郵資,100\nq-1,補助款,甲組,業務費,雜支,500\n')
    R.check('#205 匯入預覽：同一檔案中同編號用於兩個科目', sum('已用於' in e for e in pv['errors']) == 2, pv['errors'])
    R.expect_error('#205 匯入：編號重複整批擋下', c.err('import_budget', project_id=pid, mode='append', rows=pv['rows'], filenames=pv['filenames'], confirm_new_options=True), '已用於')
    R.check('#205 匯入被擋下時資料庫不變', snapshot() == before, snapshot())
    pv = preview('swap.csv', HB + 'TJ2-S,補助款,甲組,業務費,印刷費,1000\nTJ2-B2,補助款,甲組,業務費,雜支,500\n')
    R.check('#205 匯入預覽：兩科目互換編號可通過（變更 2 個科目）', not pv['errors'] and counts(pv) == (0, 2, 0, 2), (pv['errors'], counts(pv)))
    run_import(pv)
    R.check('#205 匯入：互換編號後兩科目各自更新', item(pid, '乙組', '印刷費')['budget_code'] == 'TJ2-S' and item(pid, '乙組', '雜支')['budget_code'] == 'TJ2-B2', snapshot())
    run_import(preview('swap-back.csv', HB + 'TJ2-B2,補助款,甲組,業務費,印刷費,1000\nTJ2-S,補助款,甲組,業務費,雜支,500\n'))
    R.check('#205 換回後資料與換之前相同', snapshot() == before, snapshot())
    pv = preview('mismatch.csv', HB + ',補助款,乙組,業務費,雜支,999\nTJ2-X,補助款,甲組,業務費,郵資,100\n')
    mismatch = [e for e in pv['errors'] if '初始預算不同' in e]
    R.check('#181 匯入預覽：金額不同列出檔名、列號、組合與兩邊金額', len(mismatch) == 1 and 'mismatch.csv 第 2 列' in mismatch[0] and '乙組' in mismatch[0] and '雜支' in mismatch[0] and '系統金額 400 元' in mismatch[0] and '檔案金額 999 元' in mismatch[0], pv['errors'])
    R.expect_error('#181 匯入：金額不同整批擋下', c.err('import_budget', project_id=pid, mode='append', rows=pv['rows'], filenames=pv['filenames'], confirm_new_options=True), '初始預算不同')
    R.check('#181 匯入：金額不同時資料庫不變（含同批可更新的編號）', snapshot() == before, snapshot())
    pv = preview('old.csv', '經費類別,單位,經費屬性,預算科目,初始預算\n補助款,甲組,業務費,印刷費,1000\n')
    R.check('#181 舊範本（無編號欄）可預覽、列為不變', not pv['errors'] and counts(pv) == (0, 1, 0, 0), (pv['errors'], counts(pv)))
    run_import(pv)
    R.check('#181 舊範本匯入不清除既有編號', snapshot() == before, snapshot())
    pv = preview('long.csv', HB + ('Y'*51) + ',補助款,甲組,業務費,印刷費,1000\n')
    R.check('#181 匯入預覽：編號超過 50 字報錯', any('50 字' in e for e in pv['errors']), pv['errors'])
    st, h, tpl = c.get('/api/template.csv')
    R.check('#181 預算範本第一欄為預算編號', tpl.decode('utf-8-sig').splitlines()[0].split(',')[0] == '預算編號', tpl[:80])

    # current budget download round-trip
    st, h, cur = c.get('/api/current-budget.csv', project_id=pid)
    lines = cur.decode('utf-8-sig').splitlines()
    R.check('#181 下載目前預算明細：UTF-8 BOM、欄位與範本相同、含全部明細', st == 200 and cur[:3] == b'\xef\xbb\xbf' and lines[0] == tpl.decode('utf-8-sig').splitlines()[0] and len(lines) == 1 + len(before), lines[:3])
    R.check('#205 下載目前預算明細：同科目各列帶相同編號', sum(1 for line in lines[1:] if line.startswith('TJ2-B2,')) == 2, lines)
    pv = c.post('/api/preview', {'project_id': pid, 'mode': 'append', 'files': [Client.file('current.csv', cur)]})
    R.check('#181 目前預算明細原檔重匯預覽：新增 0、全部不變、編號無變更', not pv['errors'] and counts(pv) == (0, len(before), 0, 0), (pv['errors'], counts(pv)))
    res = run_import(pv)
    R.check('#181 目前預算明細原檔重匯：資料庫不變', counts(res) == (0, len(before), 0, 0) and snapshot() == before, (res, snapshot()))
    st, h, cur = c.get('/api/current-budget.csv', project_id=pid)
    pv = c.post('/api/preview', {'project_id': pid, 'mode': 'replace', 'files': [Client.file('current.csv', cur)]})
    R.check('#205 取代模式預覽：以檔案重新設定編號（不比對既有編號）', not pv['errors'] and pv['code_new_count'] == 4 and pv['code_changed_count'] == 0, (pv['errors'], counts(pv)))
    new_app.DB_PATH = saved_db_path


    # no codes anywhere -> identical to the pre-change version (HEAD)
    head = load_head_app(PRE_181_REV)
    for b in budgets(pid):
        if b['budget_code']: c.act('budget_code_save', data=dict(project_id=pid, source=b['source'], category=b['category'], subject=b['subject'], budget_code=''))
    data = c.data()
    for project_id, owners in ((main_pid, sorted({b['owner'] for b in data['budgets'] if b['project_id'] == main_pid})), (pid, ['甲組', '乙組'])):
        for rt in ('general', 'reconciliation'):
            same = same_except_192(undo_200(undo_195(new_app.build_export_sheets(data, project_id, owners, True, rt))), undo_200(undo_195(rename_169(head.build_export_sheets(data, project_id, owners, True, rt)), drop_notes_sheet=True), rename=False))
            R.check(f'#181 無編號時匯出與第 181 項改版前逐欄相同（專案 {project_id}、{rt}）', same)
    head.DB_PATH = new_app.DB_PATH = srv.db
    with new_app.connect() as db: now_flow = new_app.flow_change_report(db, pid, '2026-01-01', '2026-12-31', include_category=True, split_codes=True)
    with head.connect() as db: old_flow = head.flow_change_report(db, pid, '2026-01-01', '2026-12-31', include_category=True)
    R.check('#181 無編號時流用變更匯出資料與改版前相同', now_flow == old_flow, (now_flow, old_flow))
    st, _, b = c.get('/api/export', kind='flowchanges', project_id=pid, date_from='2026/01/01', date_to='2026/12/31')
    R.check('#181 無編號時流用變更 Excel 不顯示編號欄', list(xlsx_sheets(b)['總表'].iter_rows(values_only=True))[0][0] == '經費類別')
    new_app.DB_PATH = saved_db_path


def backup_kind(name):
    match = MIGRATION_TEST_APP.AUTO_BACKUP_NAME.fullmatch(name)
    return match[3] if match else None


def backup_names(folder):
    return {p.name for p in folder.glob('經費管理_*.db')} if folder.is_dir() else set()


def check_164(main_pid):
    R.sec('S164 自動備份')
    app_mod = MIGRATION_TEST_APP
    folder = RUN / '備份'
    today = date.today().strftime('%Y%m%d')
    dailies = lambda f: sorted(n for n in backup_names(f) if '_每日' in n)
    ops = lambda f: sorted(n for n in backup_names(f) if '_操作前_' in n)
    R.check('#164 啟動後當日每日備份只有 1 份', len([n for n in dailies(folder) if n.startswith(f'經費管理_{today}-')]) == 1, dailies(folder))
    restart_db = RUN / 'restart164.db'; restart_db.write_bytes(c.get('/api/backup')[2])
    s2 = Server(restart_db, find_free_port({PORT, SMTP_PORT})).start(); s2.stop()
    R.check('#164 同日再啟動不重複產生每日備份', len([n for n in dailies(folder) if n.startswith(f'經費管理_{today}-')]) == 1, dailies(folder))
    sample = sorted(backup_names(folder))[0]
    sample_bytes = (folder / sample).read_bytes()

    # first start in an empty folder; daily retention 14
    empty_dir = RUN / 'fresh164-empty'; empty_dir.mkdir(exist_ok=True); (empty_dir / 'f.db').write_bytes(sample_bytes)
    s3 = Server(empty_dir / 'f.db', find_free_port({PORT, SMTP_PORT})).start(); s3.stop()
    first = dailies(empty_dir / '備份')
    R.check('#164 備份資料夾不存在時啟動，建立資料夾並產生 1 份每日備份', len(first) == 1 and first[0].startswith(f'經費管理_{today}-'), first)
    keep_dir = RUN / 'fresh164-keep'; (keep_dir / '備份').mkdir(parents=True, exist_ok=True); (keep_dir / 'f.db').write_bytes(sample_bytes)
    fake_daily = [f'經費管理_202001{d:02d}-000000_每日.db' for d in range(1, 17)]
    for n in fake_daily: (keep_dir / '備份' / n).write_bytes(sample_bytes)
    (keep_dir / '備份' / 'keep.txt').write_text('x'); (keep_dir / '備份' / '經費管理_手動.db').write_bytes(sample_bytes)
    s4 = Server(keep_dir / 'f.db', find_free_port({PORT, SMTP_PORT})).start(); s4.stop()
    left = dailies(keep_dir / '備份')
    R.check('#164 每日備份超過 14 份時刪除最舊的', len(left) == 14 and set(fake_daily[:3]).isdisjoint(left) and set(fake_daily[3:]) <= set(left) and any(n.startswith(f'經費管理_{today}-') for n in left), left)
    R.check('#164 清理不動不符檔名格式的檔案', (keep_dir / '備份' / 'keep.txt').exists() and (keep_dir / '備份' / '經費管理_手動.db').exists())

    # startup backup failure does not block startup
    bad_dir = RUN / 'fresh164-bad'; bad_dir.mkdir(exist_ok=True); (bad_dir / 'f.db').write_bytes(sample_bytes); (bad_dir / '備份').write_text('not a folder')
    bad_port = find_free_port({PORT, SMTP_PORT}); s5 = Server(bad_dir / 'f.db', bad_port).start()
    try: bad_state = Client(bad_port).data()
    finally: s5.stop()
    R.check('#164 啟動時備份失敗不擋使用，bootstrap 回報錯誤', bool(bad_state['auto_backup']['last_error']) and isinstance(bad_state['projects'], list), bad_state.get('auto_backup'))

    # every listed operation creates exactly one pre-operation backup
    pid = mkproject('P-164', total=100000)
    c.act('reference_save_many', project_id=pid, kind='owner', values=['甲組'])
    c.act('reference_save_many', project_id=pid, kind='subject', values=['印刷費', '雜支'])
    for subj in ('印刷費', '雜支'): c.act('budget_save', data=dict(project_id=pid, source='補助款', owner='甲組', subject=subj, category='業務費', initial=1000))
    def new_backups(fn):
        before = backup_names(folder)
        try: fn()
        except ApiError: pass
        return sorted(backup_names(folder) - before)
    throwaway = mkproject('P-164-DEL')
    cases = [
        ('匯入預算1筆', lambda: c.act('import_budget', project_id=pid, rows=[{'source': ''}])),
        ('匯入核銷1筆', lambda: c.act('import_expenses', project_id=pid, rows=[{}])),
        ('匯入流用1筆', lambda: c.act('import_transfers', project_id=pid, rows=[{}])),
        ('刪除預算1筆', lambda: c.act('budget_bulk_delete', project_id=pid, ids=[999999, '999999'])),
        ('刪除核銷1筆', lambda: c.act('expense_bulk_delete', project_id=pid, ids=[999999])),
        ('刪除批次1筆', lambda: c.act('batch_bulk_delete', project_id=pid, ids=[999999])),
        ('刪除流用1筆', lambda: c.act('transfer_bulk_delete', project_id=pid, ids=[999999])),
        ('刪除保費規則1筆', lambda: c.act('rule_bulk_delete', project_id=pid, ids=[999999])),
        ('刪除選項1筆', lambda: c.act('reference_bulk_delete', project_id=pid, ids=[999999])),
        ('刪除收件人1筆', lambda: c.act('email_recipient_bulk_delete', project_id=pid, ids=[999999])),
        ('刪除寄送紀錄1筆', lambda: c.act('email_logs_delete', project_id=pid, ids=[999999])),
        ('刪除專案', lambda: c.act('project_delete', id=throwaway)),
    ]
    for reason, fn in cases:
        new = new_backups(fn)
        R.check(f'#164 操作前備份：原因「{reason}」產生 1 份', len(new) == 1 and backup_kind(new[0]) == f'操作前_{reason}' and bool(app_mod.AUTO_BACKUP_NAME.fullmatch(new[0])), new)
    R.check('#164 ids 為空不產生備份', new_backups(lambda: c.act('budget_bulk_delete', project_id=pid, ids=[])) == [])
    R.check('#164 一般存檔不產生備份', new_backups(lambda: c.act('budget_save', data=dict(project_id=pid, source='補助款', owner='甲組', subject='印刷費', category='業務費', initial=1000, id=item(pid, '甲組', '印刷費')['id']))) == [])

    # snapshot content equals the state before the operation
    batch = create_test_batch(pid, '', '164 批次')
    e_ids = [c.act('expense_save', data=dict(project_id=pid, batch_id=batch, source='補助款', owner='甲組', subject='印刷費', category='業務費', amount=amt))['id'] for amt in (10, 20)]
    new = new_backups(lambda: c.act('expense_bulk_delete', project_id=pid, ids=[e_ids[0]]))
    with closing_db(folder / new[0]) as snap: snap_ids = {r[0] for r in snap.execute('SELECT id FROM expenses WHERE project_id=?', (pid,))}
    live_ids = {x['id'] for x in c.data()['expenses'] if x['project_id'] == pid}
    R.check('#164 刪除核銷前快照內容為刪除前資料', backup_kind(new[0]) == '操作前_刪除核銷1筆' and set(e_ids) <= snap_ids and e_ids[0] not in live_ids, (new, snap_ids, live_ids))
    before_count = len(budgets(pid))
    pv = c.post('/api/preview', {'project_id': pid, 'files': [Client.file('b164.csv', '經費類別,單位,經費屬性,預算科目,初始預算\n補助款,甲組,業務費,郵資,10\n')]})
    new = new_backups(lambda: c.act('import_budget', project_id=pid, rows=pv['rows'], filenames=pv['filenames'], confirm_new_options=True))
    with closing_db(folder / new[0]) as snap: snap_count = snap.execute('SELECT COUNT(*) FROM budget_items WHERE project_id=?', (pid,)).fetchone()[0]
    R.check('#164 匯入前快照的預算筆數等於匯入前', snap_count == before_count and len(budgets(pid)) == before_count + 1, (new, snap_count, before_count))

    # pre-operation retention 20
    fake_ops = [f'經費管理_201901{d:02d}-000000_操作前_刪除預算1筆.db' for d in range(1, 23)]
    for n in fake_ops: (folder / n).write_bytes(sample_bytes)
    (folder / 'keep.txt').write_text('x')
    new_backups(lambda: c.act('budget_bulk_delete', project_id=pid, ids=[999999]))
    left = ops(folder); kept_fakes = [n for n in fake_ops if n in left]
    R.check('#164 操作前備份超過 20 份時刪除最舊的', len(left) == 20 and kept_fakes == fake_ops[len(fake_ops) - len(kept_fakes):], (len(left), kept_fakes))
    R.check('#164 操作前清理不動其他檔案與每日備份', (folder / 'keep.txt').exists() and len(dailies(folder)) >= 1)

    # pre-operation backup failure blocks the operation
    saved = RUN / '備份_saved'; folder.rename(saved); folder.write_text('not a folder')
    try:
        target = item(pid, '甲組', '雜支')['id']; snap_before = sorted(b['id'] for b in budgets(pid))
        R.expect_error('#164 操作前備份失敗時擋下操作並提示', c.err('budget_bulk_delete', project_id=pid, ids=[target]), '自動備份失敗，這次操作未執行')
        R.check('#164 操作前備份失敗時資料庫不變', sorted(b['id'] for b in budgets(pid)) == snap_before)
        R.check('#164 備份失敗後 bootstrap 回報錯誤', bool(c.data()['auto_backup']['last_error']))
    finally:
        folder.unlink(); saved.rename(folder)
    new_backups(lambda: c.act('budget_bulk_delete', project_id=pid, ids=[999999]))
    R.check('#164 下次備份成功後清除錯誤', c.data()['auto_backup']['last_error'] == '', c.data()['auto_backup'])

    # list API and bootstrap state
    listing = json.loads(c.get('/api/auto-backups')[2]); items = listing['backups']
    keys_ok = all(set(x) == {'name', 'time', 'kind', 'reason', 'size'} for x in items)
    order_ok = all(a['time'] >= b['time'] for a, b in zip(items, items[1:]))
    R.check('#164 自動備份清單：欄位完整、新到舊、附資料夾路徑', keys_ok and order_ok and listing['path'] == str(folder) and len(items) == len(backup_names(folder)), (listing['path'], items[:3]))
    R.check('#164 清單種類與原因：每日備份／操作前原因／升級前（第 163 項）', all((x['kind'] == '每日' and x['reason'] == '每日備份') or (x['kind'] == '操作前' and x['reason'] and not x['reason'].startswith('操作前')) or (x['kind'] == '升級前' and x['reason'].startswith('升級前（版本 ')) for x in items), [x for x in items if x['kind'] not in ('每日', '操作前')][:5])
    R.check('#164 bootstrap 最近備份時間＝清單第一筆', c.data()['auto_backup']['last_time'] == items[0]['time'], (c.data()['auto_backup'], items[0]))

    # restore-auto: rejections, ledger-issue confirmation, success
    codes_now = lambda: sorted(p['code'] for p in c.data()['projects'])
    state = codes_now()
    for bad in ('../經費管理_20260101-000000_每日.db', 'x/經費管理_20260101-000000_每日.db', '經費管理_20000101-000000_每日.db', 'keep.txt'):
        try: c.post('/api/restore-auto', {'name': bad}); rejected = False
        except ApiError: rejected = True
        R.check(f'#164 自動備份還原拒絕不合法名稱：{bad}', rejected and codes_now() == state)
    issue_file = folder / '經費管理_20000102-000000_操作前_還原前.db'; issue_file.write_bytes(c.get('/api/backup')[2])
    with closing_db(issue_file) as audit:
        exp_id = audit.execute('SELECT id FROM expenses WHERE project_id=? LIMIT 1', (main_pid,)).fetchone()[0]
        audit.execute('UPDATE expenses SET amount=9000000 WHERE id=?', (exp_id,)); audit.commit()
    amount_before = next(x['amount'] for x in c.data()['expenses'] if x['id'] == exp_id)
    res = c.post('/api/restore-auto', {'name': issue_file.name})
    R.check('#164 自動備份還原有帳務問題時先要求確認且不取代', res.get('confirmation_required') and bool(res.get('issues')) and next(x['amount'] for x in c.data()['expenses'] if x['id'] == exp_id) == amount_before, res)
    issue_file.unlink()
    # S11 already restored an over-cap backup on purpose, so the current data needs the ledger confirmation
    newest = new_backups(lambda: c.act('budget_bulk_delete', project_id=pid, ids=[999999]))[0]
    result = {}
    new = new_backups(lambda: result.update(c.post('/api/restore-auto', {'name': newest, 'confirm_ledger_issues': True})))
    R.check('#164 自動備份還原成功，還原前另存「還原前」快照、資料一致', result.get('ok') and len(new) == 1 and backup_kind(new[0]) == '操作前_還原前' and codes_now() == state, (result, new, codes_now()))
    result = {}
    new = new_backups(lambda: result.update(c.post('/api/restore', {'data': base64.b64encode((folder / newest).read_bytes()).decode(), 'confirm_ledger_issues': True})))
    R.check('#164 自動備份檔可用既有「還原資料庫備份」還原，且也產生「還原前」快照', result.get('ok') and len(new) == 1 and backup_kind(new[0]) == '操作前_還原前' and codes_now() == state, (result, new))
    bad_integrity = []
    for n in sorted(backup_names(folder)):
        with closing_db(folder / n) as db: value = db.execute('PRAGMA integrity_check').fetchone()[0]
        if value != 'ok': bad_integrity.append((n, value))
    R.check('#164 所有自動備份檔 integrity_check 為 ok', not bad_integrity, bad_integrity)


def closing_db(path):
    from contextlib import closing
    return closing(sqlite3.connect(path))


def check_182(main_pid):
    R.sec('S182 PDF 欄寬')
    import reportlab.platypus as rp
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.units import mm
    new_app = MIGRATION_TEST_APP; old_app = load_head_app(PRE_182_REV)
    pid = mkproject('P-182', total=5000000)
    c.act('reference_save_many', project_id=pid, kind='owner', values=['甲組'])
    c.act('reference_save_many', project_id=pid, kind='subject', values=['國內外專家學者出席費及差旅交通費', '印刷費'])
    c.act('budget_save', data=dict(project_id=pid, source='補助款', owner='甲組', subject='國內外專家學者出席費及差旅交通費', category='業務費', initial=1234567, budget_code='TJ2-115A00503-025'))
    c.act('budget_save', data=dict(project_id=pid, source='補助款', owner='甲組', subject='印刷費', category='業務費', initial=2000))
    st, _, pdf = c.get('/api/export-data', project_id=pid, scope='all', format='pdf', owner=['甲組'])
    R.check('#182 含預算編號的 PDF 匯出成功', st == 200 and pdf[:4] == b'%PDF', (st, pdf[:20]))
    usable = landscape(A4)[0] - 24 * mm
    numeric = new_app.MONEY_EXPORT_HEADERS | {'真實執行率（%）', '預估執行率（%）', '真實執行率（占專案總額）', '預估執行率（占專案總額）'}
    def capture(mod, sheets):
        captured = []; orig = rp.LongTable
        class Capture(orig):
            def __init__(self, data, colWidths=None, *args, **kw):
                if sys._getframe(1).f_code.co_name == 'make_pdf_sheets': captured.append(([list(row) for row in data], list(colWidths)))
                super().__init__(data, colWidths, *args, **kw)
        rp.LongTable = Capture
        try: mod.make_pdf_sheets(sheets)
        finally: rp.LongTable = orig
        return captured
    def lines(cell, width):
        cell.wrap(width - 10, 10 ** 6); return len(cell.blPara.lines)
    data = c.data()
    for project_id, owners, strict in ((main_pid, sorted({b['owner'] for b in data['budgets'] if b['project_id'] == main_pid}), False), (pid, ['甲組'], True)):
        _, sheets = new_app.build_export_sheets(data, project_id, owners, True, 'general')
        sheets = [s for s in sheets if s[0] == '專案經費總表' or s[0].endswith('_經費')]
        new_tables = capture(new_app, sheets); old_tables = capture(old_app, sheets)
        same_cells = len(new_tables) == len(old_tables) == len(sheets) and all([[x.text for x in r] for r in nd] == [[x.text for x in r] for r in od] for (nd, _), (od, _) in zip(new_tables, old_tables))
        R.check(f'#182 專案 {project_id}：PDF 欄位與資料和改前相同', same_cells)
        R.check(f'#182 專案 {project_id}：總寬不超出頁面', all(sum(w) <= usable + 0.01 for _, w in new_tables), [round(sum(w), 1) for _, w in new_tables])
        wrapped = []
        for (nd, nw), (name, headers, _) in zip(new_tables, sheets):
            for i, h in enumerate(headers):
                if h in numeric:
                    wrapped += [(name, h, r[i].text) for r in nd[1:] if lines(r[i], nw[i]) > 1]
        R.check(f'#182 專案 {project_id}：金額與執行率欄不換行', not wrapped, wrapped[:5])
        new_lines = old_lines = 0
        for (nd, nw), (od, ow), (name, headers, _) in zip(new_tables, old_tables, sheets):
            if '預算科目' not in headers: continue
            i = headers.index('預算科目')
            new_lines += sum(lines(r[i], nw[i]) for r in nd[1:]); old_lines += sum(lines(r[i], ow[i]) for r in od[1:])
        R.check(f'#182 專案 {project_id}：科目欄換行行數{"少於" if strict else "不多於"}改前（{new_lines} vs {old_lines}）', new_lines < old_lines if strict else new_lines <= old_lines, (new_lines, old_lines))

def db_dump(path, skip_cols=None):
    """All rows of all tables (budget_code optionally skipped) for content comparison."""
    skip_cols = skip_cols or {}
    with closing_db(path) as db:
        tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name!='project_notes' ORDER BY name")]  # #199 已刪除的筆記表
        out = {}
        for t in tables:
            cols = [r[1] for r in db.execute(f'PRAGMA table_info("{t}")') if r[1] not in skip_cols.get(t, ())]
            out[t] = sorted(tuple(r) for r in db.execute(f'SELECT {",".join(chr(34) + x + chr(34) for x in cols)} FROM "{t}"'))
            if t == 'app_settings':  # schema_vN_* rows are upgrade bookkeeping (#184), not user data
                out[t] = [r for r in out[t] if not str(r[0]).startswith('schema_v')]
        return out


def db_version(path):
    with closing_db(path) as db: return db.execute('PRAGMA user_version').fetchone()[0]


def db_shape(path):
    with closing_db(path) as db:
        # #199：筆記資料表 project_notes 依使用者決定刪除，不列入新舊結構比對。
        tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name!='project_notes' ORDER BY name")]
        return ({t: [tuple(r)[1:6] for r in db.execute(f'PRAGMA table_info("{t}")')] for t in tables},
                sorted(r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='index' AND tbl_name!='project_notes'")),
                sorted(r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name!='project_notes'")))


def file_hash(path):
    import hashlib
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def check_205():
    R.sec('S205 預算編號改為同科目共用（資料版本 2→3）')
    new_app = MIGRATION_TEST_APP; saved_db_path = new_app.DB_PATH
    CUR = new_app.SCHEMA_VERSION
    d = RUN / 's205-migrate'; d.mkdir(exist_ok=True); path = d / 'v2.db'
    old = load_head_app(PRE_205_REV); old.DB_PATH = path; old.initialize()
    old.apply_action({'op': 'project_save', 'data': dict(name='升級專案', code='MIG-205', start_date='2026/01/01', end_date='2026/12/31', total_budget=100000, unit='u', contact='c', phone='1', email='m@example.test')})
    opid = sqlite3.connect(path).execute('SELECT id FROM projects').fetchone()[0]
    old.apply_action({'op': 'reference_save_many', 'project_id': opid, 'kind': 'owner', 'values': ['甲組', '乙組', '丙組']})
    old.apply_action({'op': 'reference_save_many', 'project_id': opid, 'kind': 'subject', 'values': ['印刷費', '雜支', '郵資', '工讀費', '差旅費']})
    rows = [('甲組', '印刷費', 'A-1'), ('乙組', '印刷費', 'A-1'), ('丙組', '印刷費', ''),  # consistent, one blank -> A-1
            ('甲組', '雜支', 'B-1'), ('乙組', '雜支', 'B-2'),                          # units disagree -> left unset
            ('甲組', '郵資', 'C-1'), ('甲組', '工讀費', 'c-1'),                         # same code on two subjects (case-insensitive) -> both unset
            ('甲組', '差旅費', '')]                                                       # no code
    for owner, subject, code in rows:
        old.apply_action({'op': 'budget_save', 'data': dict(project_id=opid, source='補助款', owner=owner, subject=subject, category='業務費', initial=100, budget_code=code)})
    before_version = db_version(path)
    before = db_dump(path, {'budget_items': ('budget_code',)})
    try:
        new_app.DB_PATH = path; new_app.initialize()
        with closing_db(path) as db:
            db.row_factory = sqlite3.Row
            cols = [r[1] for r in db.execute('PRAGMA table_info(budget_items)')]
            stored = {(r['subject']): r['code'] for r in db.execute('SELECT bs.name AS subject,bc.code FROM budget_codes bc JOIN budget_subjects bs ON bs.id=bc.budget_subject_id')}
            skipped = json.loads(db.execute("SELECT value FROM app_settings WHERE key='schema_v3_skipped_budget_codes'").fetchone()[0])
        after = db_dump(path)
        R.check(f'#205 改版前程式建立的版本 {before_version} 資料庫升級為 {CUR}', before_version == 2 and db_version(path) == CUR, (before_version, db_version(path)))
        R.check('#205 升級後預算明細不再有 budget_code 欄', 'budget_code' not in cols, cols)
        R.check('#205 升級：各單位一致的編號搬到共用表（空白不影響），衝突的不猜、留空', stored == {'印刷費': 'A-1'}, stored)
        R.check('#205 升級：衝突科目記錄原因（各單位不同、與其他科目重複）', sorted((x['combo'].split('／')[-1], x['reason']) for x in skipped) == [('工讀費', '編號與其他科目重複'), ('郵資', '編號與其他科目重複'), ('雜支', '各單位編號不同')], skipped)
        R.check('#205 升級後其他資料表與預算明細內容不變', {k: v for k, v in after.items() if k != 'budget_codes'} == before, [t for t in before if before[t] != after.get(t)])
        ups = sorted(n for n in backup_names(d / '備份') if f'_升級前_v2至v{CUR}' in n)
        R.check(f'#205 升級前產生「升級前_v2至v{CUR}」備份', len(ups) == 1, sorted(backup_names(d / '備份')))
        fresh = d / 'fresh.db'; new_app.DB_PATH = fresh; new_app.initialize()
        R.check('#205 全新資料庫與升級後資料庫結構相同（欄位、索引、觸發器）', db_shape(fresh) == db_shape(path), (db_shape(fresh)[0].get('budget_items'), db_shape(path)[0].get('budget_items')))
    finally:
        new_app.DB_PATH = saved_db_path
    # restoring a pre-#205 (version 2) backup: the ledger check runs before the upgrade and must not need budget_codes
    b = budgets(c.project('P-MAIN')['id'])[0]
    c.act('budget_code_save', data=dict(project_id=b['project_id'], source=b['source'], category=b['category'], subject=b['subject'], budget_code='RST-1'))
    codes_before = sorted((x['id'], x['budget_code']) for x in c.data()['budgets'])
    restore = d / 'restore-v2.db'; restore.write_bytes(c.get('/api/backup')[2])
    with closing_db(restore) as db: to_pre205_layout(db, 2); db.commit()
    res = c.post('/api/restore', {'data': base64.b64encode(restore.read_bytes()).decode(), 'confirm_ledger_issues': True})
    codes_after = sorted((x['id'], x['budget_code']) for x in c.data()['budgets'])
    R.check('#205 還原改版前（版本 2）的備份：自動升級、每筆預算明細的編號不變', res.get('ok') and db_version(srv.db) == CUR and codes_after == codes_before and any(code == 'RST-1' for _, code in codes_after), (res, db_version(srv.db)))


def check_163(main_pid):
    R.sec('S163 資料升級機制')
    new_app = MIGRATION_TEST_APP; saved_db_path = new_app.DB_PATH
    CUR = new_app.SCHEMA_VERSION  # current schema version; #163 baseline is 1, later items bump it
    upgrade_names = lambda d: sorted(n for n in backup_names(d / '備份') if '_升級前_' in n)
    current = c.get('/api/backup')[2]
    def legacy_copy(path, mutate=None):
        path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(current)
        with closing_db(path) as db:
            to_pre205_layout(db, 0, with_code=False)  # version 0 had no budget codes at all
            if mutate: mutate(db)
            db.commit()
        return path
    try:
        # 1. fresh database: version 1 and the same structure as the pre-#163 program builds
        d = RUN / 's163-fresh'; d.mkdir(exist_ok=True)
        new_app.DB_PATH = d / 'new.db'; new_app.initialize()
        old_app = load_head_app(PRE_163_REV); old_app.DB_PATH = d / 'old.db'; old_app.initialize()
        R.check(f'#163 全新資料庫 user_version={CUR} 且不產生升級前備份', db_version(d / 'new.db') == CUR and not upgrade_names(d), (db_version(d / 'new.db'), upgrade_names(d)))
        new_shape, old_shape = db_shape(d / 'new.db'), db_shape(d / 'old.db')
        # #205: budget_code moved from budget_items to the budget_codes table (+ its two cleanup triggers); nothing else changes.
        exp_tables = dict(old_shape[0]); exp_tables['budget_items'] = [col for col in exp_tables['budget_items'] if col[0] != 'budget_code']
        exp_tables['budget_codes'] = new_shape[0].get('budget_codes')
        expected = (exp_tables, sorted(old_shape[1] + [n for n in new_shape[1] if 'budget_codes' in n]), sorted(old_shape[2] + ['budget_code_orphan_delete', 'budget_code_orphan_update']))
        R.check('#163 全新資料庫結構與改版前逐一相同（欄位、索引、觸發器；除第 205 項的編號表）', new_shape == expected, [k for k in expected[0] if expected[0][k] != new_shape[0].get(k)] or (set(expected[1]) ^ set(new_shape[1]), set(expected[2]) ^ set(new_shape[2])))

        # 2. rich legacy database (version 0, no budget_code) upgraded through a real server start
        legacy = legacy_copy(RUN / 's163-legacy' / 'l.db')
        before = db_dump(legacy)
        s = Server(legacy, find_free_port({PORT, SMTP_PORT})).start(); s.stop()
        after = db_dump(legacy)
        with closing_db(legacy) as db: has_col = 'budget_code' in {r[1] for r in db.execute('PRAGMA table_info(budget_items)')}
        R.check(f'#163 舊資料庫升級為 user_version={CUR}、建立空的預算編號表（#205）', db_version(legacy) == CUR and not has_col and after.get('budget_codes') == [], (db_version(legacy), has_col, after.get('budget_codes')))
        R.check('#163 舊資料庫升級後各表內容不變', {k: v for k, v in after.items() if k != 'budget_codes'} == before, [t for t in before if before[t] != after.get(t)])
        ups = upgrade_names(legacy.parent)
        R.check(f'#163 升級前產生 1 份「升級前_v0至v{CUR}」備份，內容為升級前', len(ups) == 1 and f'_升級前_v0至v{CUR}' in ups[0] and db_version(legacy.parent / '備份' / ups[0]) == 0 and db_dump(legacy.parent / '備份' / ups[0]) == before, ups)
        s = Server(legacy, find_free_port({PORT, SMTP_PORT})).start(); s.stop()
        R.check('#163 再次啟動不再升級也不再備份', upgrade_names(legacy.parent) == ups and db_version(legacy) == CUR)

        # 3. legacy database created by the pre-#181 program
        d3 = RUN / 's163-old181'; d3.mkdir(exist_ok=True)
        old181 = load_head_app(PRE_181_REV); old181.DB_PATH = d3 / 'o.db'; old181.initialize()
        old181.apply_action({'op': 'project_save', 'data': dict(name='舊版專案', code='OLD-1', start_date='2026/01/01', end_date='2026/12/31', total_budget=1000, unit='u', contact='c', phone='1', email='o@example.test')})
        opid = sqlite3.connect(d3 / 'o.db').execute('SELECT id FROM projects').fetchone()[0]
        old181.apply_action({'op': 'reference_save_many', 'project_id': opid, 'kind': 'owner', 'values': ['甲組']})
        old181.apply_action({'op': 'reference_save_many', 'project_id': opid, 'kind': 'subject', 'values': ['印刷費']})
        old181.apply_action({'op': 'budget_save', 'data': dict(project_id=opid, source='補助款', owner='甲組', subject='印刷費', category='業務費', initial=300)})
        old_before = db_dump(d3 / 'o.db')
        new_app.DB_PATH = d3 / 'o.db'; new_app.initialize()
        R.check('#163 改版前程式（e18916f）建立的資料庫升級後資料完整', db_version(d3 / 'o.db') == CUR and {k: v for k, v in db_dump(d3 / 'o.db').items() if k != 'budget_codes'} == old_before and len(upgrade_names(d3)) == 1, (db_version(d3 / 'o.db'), upgrade_names(d3)))

        # 4. injected failing migration: file unchanged, version unchanged, backup kept
        d4 = legacy_copy(RUN / 's163-inject' / 'i.db'); h4 = file_hash(d4)
        original = new_app.MIGRATIONS[1]
        def failing(db):
            original(db); db.execute("UPDATE projects SET name='升級失敗測試'"); raise RuntimeError('注入的升級失敗')
        new_app.MIGRATIONS[1] = failing; new_app.DB_PATH = d4; err = None
        try: new_app.initialize()
        except new_app.StartupDatabaseError as e: err = e
        finally: new_app.MIGRATIONS[1] = original
        R.check('#163 升級步驟失敗：回報 upgrade 錯誤並附升級前備份路徑', err is not None and err.kind == 'upgrade' and Path(err.backup).exists() and '注入的升級失敗' in err.detail, err and err.payload())
        R.check('#163 升級步驟失敗：資料庫檔案與升級前完全相同（雜湊）、版本仍為 0', file_hash(d4) == h4 and db_version(d4) == 0)
    finally:
        new_app.DB_PATH = saved_db_path

    # 5. natural failure through a real server: foreign key violation -> blocked mode
    def break_fk(db):
        db.execute('DROP TRIGGER IF EXISTS expense_budget_fk_scope')
        db.execute('UPDATE expenses SET budget_item_id=999999 WHERE id=(SELECT MIN(id) FROM expenses)')
    d5 = legacy_copy(RUN / 's163-fail' / 'f.db', break_fk); h5 = file_hash(d5)
    port = find_free_port({PORT, SMTP_PORT}); s = Server(d5, port).start()
    try:
        c5 = Client(port)
        st, _, body = c5.get('/api/data'); info = json.loads(body).get('startup_error') or {}
        R.check('#163 升級失敗時伺服器照常啟動、健康檢查正常', c5.get('/api/health')[0] == 200)
        R.check('#163 升級失敗時 /api/data 回 503 並帶 upgrade 錯誤與備份路徑', st == 503 and info.get('kind') == 'upgrade' and info.get('backup', '').endswith('.db') and Path(info['backup']).exists(), (st, info))
        st2, _, _ = c5.raw('POST', '/api/action', json.dumps({'op': 'project_save', 'data': {}}).encode(), {'Content-Type': 'application/json'})
        R.check('#163 升級失敗時寫入 API 也回 503', st2 == 503, st2)
    finally: s.stop()
    R.check('#163 升級失敗後資料庫檔案完全不變（雜湊）', file_hash(d5) == h5 and db_version(d5) == 0)

    # 6. newer database: not opened, not written
    d6 = RUN / 's163-newer' / 'n.db'; d6.parent.mkdir(parents=True, exist_ok=True); d6.write_bytes(current)
    with closing_db(d6) as db: db.execute('PRAGMA user_version=99'); db.commit()
    h6 = file_hash(d6); port = find_free_port({PORT, SMTP_PORT}); s = Server(d6, port).start()
    try:
        st, _, body = Client(port).get('/api/data'); info = json.loads(body).get('startup_error') or {}
        R.check(f'#163 資料版本較新：/api/data 回 503，附資料版本 99 與程式支援版本 {CUR}', st == 503 and info.get('kind') == 'newer' and info.get('version') == 99 and info.get('supported_version') == CUR, (st, info))
    finally: s.stop()
    R.check('#163 資料版本較新：檔案完全不變、不建立備份資料夾', file_hash(d6) == h6 and not (d6.parent / '備份').exists())

    # 7. restore: newer backup rejected, version-0 backup upgraded
    codes_now = lambda: sorted(p['code'] for p in c.data()['projects'])
    state = codes_now()
    newer_bytes = d6.read_bytes()
    try: c.post('/api/restore', {'data': base64.b64encode(newer_bytes).decode(), 'confirm_ledger_issues': True}); err = None
    except ApiError as e: err = e.body
    R.check('#163 還原較新版本的備份被拒且資料不變', err is not None and '較新版本' in err and codes_now() == state and db_version(srv.db) == CUR, err)
    ups_before = upgrade_names(RUN)
    old_backup = legacy_copy(RUN / 's163-restore' / 'r.db')
    res = c.post('/api/restore', {'data': base64.b64encode(old_backup.read_bytes()).decode(), 'confirm_ledger_issues': True})
    with closing_db(srv.db) as db: has_code = 'budget_code' not in {r[1] for r in db.execute('PRAGMA table_info(budget_items)')} and db.execute("SELECT 1 FROM sqlite_master WHERE name='budget_codes'").fetchone() is not None
    R.check(f'#163 還原舊版（0）備份後自動升級為 {CUR}、資料一致、留下升級前備份', res.get('ok') and db_version(srv.db) == CUR and has_code and codes_now() == state and len(upgrade_names(RUN)) == len(ups_before) + 1, (res, db_version(srv.db), has_code))

    # 8. upgrade-backup retention 5, listing reason
    d8 = legacy_copy(RUN / 's163-keep' / 'k.db'); (d8.parent / '備份').mkdir(exist_ok=True)
    fakes = [f'經費管理_201801{n:02d}-000000_升級前_v0至v{CUR}.db' for n in range(1, 7)]
    for n in fakes: (d8.parent / '備份' / n).write_bytes(current)
    others = ['經費管理_20180101-000000_每日.db', '經費管理_20180101-000000_操作前_刪除預算1筆.db']
    for n in others: (d8.parent / '備份' / n).write_bytes(current)
    port = find_free_port({PORT, SMTP_PORT}); s = Server(d8, port).start()
    try: listing = json.loads(Client(port).get('/api/auto-backups')[2])['backups']
    finally: s.stop()
    left = upgrade_names(d8.parent)
    R.check('#163 升級前備份超過 5 份時刪最舊的，不影響每日與操作前備份', len(left) == 5 and set(fakes[:2]).isdisjoint(left) and all((d8.parent / '備份' / n).exists() for n in others), left)
    R.check(f'#163 自動備份清單原因顯示「升級前（版本 0→{CUR}）」', any(x['kind'] == '升級前' and x['reason'] == f'升級前（版本 0→{CUR}）' for x in listing), [x for x in listing if '升級' in x['name']][:2])


def fullwidth(text):
    """ASCII -> fullwidth (U+FF01-FF5E) for building #184 inputs."""
    return ''.join(chr(ord(ch) + 0xFEE0) if '!' <= ch <= '~' else ch for ch in text)


def check_184():
    R.sec('S184 比對與計算用欄位接受全形')
    new_app = MIGRATION_TEST_APP; saved_db_path = new_app.DB_PATH
    free_name = '講座費（上半年），含講義：第一場'
    c.act('project_save', data=dict(name=free_name, code=fullwidth('FW-184'), start_date=fullwidth('2026/01/01'), end_date='2026/12/31', total_budget=fullwidth('500,000'), unit='u', contact='c', phone=fullwidth('02-1234-5678'), email=fullwidth('fw@example.test')))
    proj = c.project('FW-184'); pid = proj['id']
    R.check('#184 專案編號、日期、總額、電話、Email 全形存成半形', proj['code'] == 'FW-184' and proj['start_date'] == '2026-01-01' and proj['total_budget'] == 500000 and proj['phone'] == '02-1234-5678' and proj['email'] == 'fw@example.test', proj)
    R.check('#184 專案名稱（自由文字）的全形標點保持不變', proj['name'] == free_name, proj['name'])
    R.expect_error('#184 專案編號轉半形後不分大小寫判為重複', c.err('project_save', data=dict(name='重複', code='fw-184', start_date='2026/01/01', end_date='2026/12/31', total_budget=1)), '已建立')
    c.act('reference_save_many', project_id=pid, kind='owner', values=['甲組'])
    c.act('reference_save_many', project_id=pid, kind='subject', values=['印刷費', '雜支'])
    c.act('budget_save', data=dict(project_id=pid, source='補助款', owner='甲組', subject='印刷費', category='業務費', initial=fullwidth('10,000'), budget_code=fullwidth('TJ2-115A00503-025')))
    b = item(pid, '甲組', '印刷費')
    R.check('#184 表單：預算編號與初始預算全形存成半形', b['budget_code'] == 'TJ2-115A00503-025' and b['initial'] == 10000, (b['budget_code'], b['initial']))
    csv_text = '預算編號,經費類別,單位,經費屬性,預算科目,初始預算\n' + f'{fullwidth("TJ2-115A00503-026")},補助款,甲組,業務費,雜支,"{fullwidth("1,234")}"\n'
    pv = c.post('/api/preview', {'project_id': pid, 'files': [Client.file('fw.csv', csv_text)]})
    R.check('#184 匯入預覽：全形預算編號與金額可通過並轉半形', not pv['errors'] and pv['rows'][0]['budget_code'] == 'TJ2-115A00503-026' and pv['rows'][0]['initial'] == 1234, (pv['errors'], pv['rows'][:1]))
    c.act('import_budget', project_id=pid, rows=pv['rows'], filenames=pv['filenames'], confirm_new_options=True)
    b2 = item(pid, '甲組', '雜支')
    R.check('#184 匯入：預算編號與金額存成半形', b2['budget_code'] == 'TJ2-115A00503-026' and b2['initial'] == 1234, (b2['budget_code'], b2['initial']))
    batch = create_test_batch(pid, '', '184 批次')
    free_note = '講座費（上半年），含講義'
    c.act('batch_save', data=dict(id=batch, project_id=pid, submitted_date='', description=free_note))
    eid = c.act('expense_save', data=dict(project_id=pid, batch_id=batch, source='補助款', owner='甲組', subject='印刷費', category='業務費', amount=fullwidth('1,234'), voucher_date=fullwidth('2026/03/01'), note=free_note))['id']
    e = next(x for x in c.data()['expenses'] if x['id'] == eid)
    R.check('#184 核銷：全形金額與憑證日期存成半形', e['amount'] == 1234 and e['voucher_date'] == '2026-03-01', (e['amount'], e['voucher_date']))
    bt = next(x for x in c.data()['batches'] if x['id'] == batch)
    R.check('#184 核銷備註與批次說明（自由文字）的全形標點保持不變', e['note'] == free_note and bt['description'] == free_note, (e['note'], bt['description']))
    c.act('transfer_save', data=dict(project_id=pid, status='executed', date=fullwidth('20260401'), source='補助款', from_owner='甲組', from_subject='印刷費', from_category='業務費', to_owner='甲組', to_subject='雜支', to_category='業務費', amount=fullwidth('100')))
    t = next(x for x in c.data()['transfers'] if x['project_id'] == pid)
    R.check('#184 流用：全形日期與金額存成半形', t['date'] == '2026-04-01' and t['amount'] == 100, (t['date'], t['amount']))
    unit_id = next(o['id'] for o in c.data()['optionRows'] if o['project_id'] == pid and o['kind'] == 'owner' and o['value'] == '甲組')
    rid = c.act('email_recipient_save', data=dict(project_id=pid, role='unit', name='全形窗口（甲組）', email=fullwidth('unit184@example.test'), unit_id=unit_id))['id']
    r = next(x for x in c.data()['email_recipients'] if x['id'] == rid)
    R.check('#184 收件人 Email 全形存成半形並通過格式檢查、姓名保持原樣', r['email'] == 'unit184@example.test' and r['name'] == '全形窗口（甲組）', (r['email'], r['name']))

    # migration 1 -> 2 on a copy of the current database
    d = RUN / 's184-migrate'; d.mkdir(exist_ok=True); copy = d / 'm.db'; copy.write_bytes(c.get('/api/backup')[2])
    with closing_db(copy) as db:
        ids = [r[0] for r in db.execute('SELECT id FROM projects ORDER BY id')][:3]
        to_pre205_layout(db, 1)  # #205: version 1 kept the code on each budget item
        db.execute('UPDATE projects SET code=? WHERE id=?', ('COL-1', ids[0])); db.execute('UPDATE projects SET code=? WHERE id=?', (fullwidth('COL-1'), ids[1]))
        db.execute('UPDATE projects SET code=?, phone=?, email=? WHERE id=?', (fullwidth('ABC-9'), fullwidth('02-9999'), fullwidth('p@example.test'), ids[2]))
        bid = db.execute('SELECT MIN(id) FROM budget_items').fetchone()[0]
        db.execute('''UPDATE budget_items SET budget_code=? WHERE id IN (SELECT b.id FROM budget_items b JOIN budget_items x ON x.id=? AND b.project_id=x.project_id
            AND b.funding_source_id=x.funding_source_id AND b.budget_attribute_id=x.budget_attribute_id AND b.budget_subject_id=x.budget_subject_id)''', (fullwidth('TJ2-9'), bid))
        recid = db.execute('SELECT MIN(id) FROM email_recipients').fetchone()[0]; db.execute('UPDATE email_recipients SET email=? WHERE id=?', (fullwidth('r@example.test'), recid))
        db.execute('UPDATE email_smtp_settings SET username=?, sender_email=?, host=? WHERE id=1', (fullwidth('user@example.test'), fullwidth('sender@example.test'), fullwidth('127.0.0.1')))
        db.commit()
        names_before = {r[0]: r[1] for r in db.execute('SELECT id,name FROM projects')}
    try:
        new_app.DB_PATH = copy; new_app.initialize()
        with closing_db(copy) as db:
            db.row_factory = sqlite3.Row
            ver = db.execute('PRAGMA user_version').fetchone()[0]
            codes = {r['id']: r['code'] for r in db.execute('SELECT id,code FROM projects')}
            p2 = db.execute('SELECT phone,email FROM projects WHERE id=?', (ids[2],)).fetchone()
            bcode = db.execute('''SELECT bc.code FROM budget_items b JOIN budget_codes bc ON bc.project_id=b.project_id AND bc.funding_source_id=b.funding_source_id
                AND bc.budget_attribute_id=b.budget_attribute_id AND bc.budget_subject_id=b.budget_subject_id WHERE b.id=?''', (bid,)).fetchone()
            bcode = bcode[0] if bcode else None
            remail = db.execute('SELECT email FROM email_recipients WHERE id=?', (recid,)).fetchone()[0]
            smtp = db.execute('SELECT username,sender_email,host FROM email_smtp_settings WHERE id=1').fetchone()
            settings = {r['key']: r['value'] for r in db.execute("SELECT key,value FROM app_settings WHERE key LIKE 'schema_v2_%' OR key='smtp_install_id'")}
            names_after = {r[0]: r[1] for r in db.execute('SELECT id,name FROM projects')}
        R.check(f'#184 版本 1 升級為版本 {new_app.SCHEMA_VERSION}（經過 1→2）', ver == new_app.SCHEMA_VERSION, ver)
        R.check('#184 升級轉換預算編號、專案編號／電話／Email、收件人 Email、寄件設定', bcode == 'TJ2-9' and codes[ids[2]] == 'ABC-9' and tuple(p2) == ('02-9999', 'p@example.test') and remail == 'r@example.test' and tuple(smtp) == ('user@example.test', 'sender@example.test', '127.0.0.1'), (bcode, codes[ids[2]], tuple(p2), remail, tuple(smtp)))
        R.check('#184 專案編號轉換後撞名：兩者保留原樣並記錄、升級成功', codes[ids[0]] == 'COL-1' and codes[ids[1]] == fullwidth('COL-1') and sorted(json.loads(settings.get('schema_v2_skipped_project_codes', '[]'))) == sorted(['COL-1', fullwidth('COL-1')]), (codes[ids[0]], codes[ids[1]], settings.get('schema_v2_skipped_project_codes')))
        R.check('#184 升級不改專案名稱等自由文字', names_after == names_before)
        ups = sorted(n for n in backup_names(d / '備份') if f'_升級前_v1至v{new_app.SCHEMA_VERSION}' in n)
        R.check(f'#184 升級前產生「升級前_v1至v{new_app.SCHEMA_VERSION}」備份', len(ups) == 1, sorted(backup_names(d / '備份')))
        alias = json.loads(settings.get('schema_v2_smtp_credential_alias', '{}'))
        accounts = new_app.smtp_credential_accounts('user@example.test')
        R.check('#184 寄件帳號轉換後保留舊憑證索引對照（升級後仍找得到原密碼）', alias == {'current': 'user@example.test', 'previous': fullwidth('user@example.test')} and accounts == [new_app._smtp_account_for_install(settings['smtp_install_id'], 'user@example.test'), new_app._smtp_account_for_install(settings['smtp_install_id'], fullwidth('user@example.test'))], (alias, accounts))
    finally:
        new_app.DB_PATH = saved_db_path
    port = find_free_port({PORT, SMTP_PORT}); s2 = Server(copy, port).start()
    try:
        Client(port).act('email_smtp_save', data=dict(host='127.0.0.1', port=SMTP_PORT, security='none', username='user@example.test', sender_email='sender@example.test', sender_name='寄件者', password='secret'))
    finally: s2.stop()
    with closing_db(copy) as db: left = db.execute("SELECT 1 FROM app_settings WHERE key='schema_v2_smtp_credential_alias'").fetchone()
    R.check('#184 重新設定寄件密碼後移除舊憑證對照', left is None)



try:
    R.sec('S0a 舊 schema 自動升級')
    check_legacy_id_upgrade()
    # ------------------------------------------------------------------
    R.sec('S0 隔離與安全')
    R.check('伺服器 DB 位於 repo 外的隔離暫存區', not is_within(srv.db, ROOT) and not is_within(srv.db, DATA_DIR))
    st, _, _ = c.raw('GET', '/api/data', headers={'Host': f'evil.example:{PORT}'})
    R.check('錯誤 Host 的 GET 被拒 (403)', st == 403, st)
    st, _, _ = c.raw('POST', '/api/action', b'{}', {'Content-Type': 'application/json', 'Origin': 'http://evil.example'})
    R.check('跨來源 Origin 的 POST 被拒 (403)', st == 403, st)
    st, _, _ = c.raw('POST', '/api/action', b'op=x', {'Content-Type': 'application/x-www-form-urlencoded'})
    R.check('非 JSON POST 被拒 (415)', st == 415, st)

    # ------------------------------------------------------------------
    R.sec('S1 專案生命週期')
    R.expect_error('缺專案名稱', c.err('project_save', data=dict(name='', code='Z', start_date='2026/01/01', end_date='2026/12/31', total_budget=1)), '專案名稱')
    R.expect_error('缺專案編號', c.err('project_save', data=dict(name='A', code='', start_date='2026/01/01', end_date='2026/12/31', total_budget=1)), '專案編號')
    R.expect_error('起日晚於迄日', c.err('project_save', data=dict(name='A', code='Z1', start_date='2026/12/31', end_date='2026/01/01', total_budget=1)), '不可晚於')
    R.expect_error('無效日期 2026/02/30', c.err('project_save', data=dict(name='A', code='Z1', start_date='2026/02/30', end_date='2026/12/31', total_budget=1)), 'yyyy/mm/dd')
    R.expect_error('負數總額', c.err('project_save', data=dict(name='A', code='Z1', start_date='2026/01/01', end_date='2026/12/31', total_budget=-1)), '不可小於 0')
    R.expect_error('錯誤千分位 1,00', c.err('project_save', data=dict(name='A', code='Z1', start_date='2026/01/01', end_date='2026/12/31', total_budget='1,00')), '格式不正確')
    R.expect_error('超過安全整數上限', c.err('project_save', data=dict(name='A', code='Z1', start_date='2026/01/01', end_date='2026/12/31', total_budget=str(2**53))), '不可超過')
    P = mkproject('P-MAIN')
    R.expect_error('專案編號重複（不分大小寫）', c.err('project_save', data=dict(name='B', code='p-main', start_date='2026/01/01', end_date='2026/12/31', total_budget=1)), '已建立')
    opts = c.data()['options'][str(P)]
    R.check('新專案預設經費類別 補助款/自籌款', set(opts['source']) == {'補助款', '自籌款'}, opts)
    R.check('新專案預設經費屬性 人事費/業務費/資本門', set(opts['category']) == {'人事費', '業務費', '資本門'}, opts)
    R.expect_error('#100 規則變化：專案總額小數不再四捨五入', c.err('project_save', data=dict(name='小數', code='P-DEC', start_date='2026/01/01', end_date='2026/12/31', total_budget='1,234.5')), '專案經費總額須為整數元')
    c.act('project_save', data=dict(name='整數', code='P-DEC', start_date='2026/01/01', end_date='2026/12/31', total_budget='1,235.0'))
    R.check('#100 千分位整數及 .0 接受', c.project('P-DEC')['total_budget'] == 1235, c.project('P-DEC')['total_budget'])
    c.act('project_save', data=dict(name='八碼日期', code='P-D8', start_date='20260101', end_date='20261231', total_budget=1))
    R.check('八碼日期 20260101 被接受並正規化', c.project('P-D8')['start_date'] == '2026-01-01', c.project('P-D8')['start_date'])

    # ------------------------------------------------------------------
    R.sec('S2 匯入預算（正常情境 + 欄名規則）')
    before = len(budgets(P))
    pv = c.post('/api/preview', {'project_id': P, 'files': [Client.file(N / '01_預算明細.csv')]})
    R.check('正常預算預覽無錯誤', not pv['errors'], pv['errors'][:3])
    R.check('預覽 80 列', len(pv['rows']) == 80, len(pv['rows']))
    R.check('預覽列出待新增單位選項 8 個', len(pv['new_options']['owner']) == 8, pv['new_options'])
    R.check('預覽不寫入資料庫', len(budgets(P)) == before)
    R.expect_error('未確認新增選項不可匯入', c.err('import_budget', project_id=P, rows=pv['rows'], filenames=pv['filenames']), '確認新增選項')
    res = c.act('import_budget', project_id=P, rows=pv['rows'], filenames=pv['filenames'], confirm_new_options=True)
    R.check('正常預算匯入 80 筆', res['count'] == 80, res)
    R.check('預算合計 = 3,000,000', sum(b['initial'] for b in budgets(P)) == 3000000, sum(b['initial'] for b in budgets(P)))
    main_before = sorted((b['id'], b['initial'], b['budget_code']) for b in budgets(P))
    res = c.act('import_budget', project_id=P, rows=pv['rows'], filenames=pv['filenames'], confirm_new_options=True)
    R.check('#181 重複匯入同一預算（同金額、無編號）全部列為不變、資料庫不變', (res.get('added_count'), res.get('unchanged_count'), res.get('code_new_count'), res.get('code_changed_count')) == (0, 80, 0, 0) and sorted((b['id'], b['initial'], b['budget_code']) for b in budgets(P)) == main_before, res)

    PX = mkproject('P-REJ1')
    pv = c.post('/api/preview', {'project_id': PX, 'files': [Client.file(X / '01_預算超過專案總額.csv')]})
    R.check('拒絕01 預覽本身可通過（金額檢查在匯入時）', True)
    R.expect_error('拒絕01 預算超過總額被阻擋', c.err('import_budget', project_id=PX, rows=pv['rows'], filenames=pv['filenames'], confirm_new_options=True), '超過專案總額')
    R.check('拒絕01 未寫入任何預算', not budgets(PX))
    R.check('拒絕01 未寫入任何選項（交易回滾）', c.data()['options'][str(PX)]['owner'] == [], c.data()['options'][str(PX)]['owner'])

    H = '單位,經費類別,經費屬性,預算科目,初始預算\n'
    cases = [
        ('未知欄名', '單位,經費類別,經費屬性,預算科目,初始預算,其他\nA,補助款,業務費,X,1,z\n', '其他'),
        ('重複欄名', '單位,單位,經費類別,經費屬性,預算科目,初始預算\nA,A,補助款,業務費,X,1\n', '重複'),
        ('舊欄名/別名（科目）', '單位,經費類別,經費屬性,科目,初始預算\nA,補助款,業務費,X,1\n', None),
        ('有資料的空白欄名', '單位,經費類別,經費屬性,預算科目,初始預算,\nA,補助款,業務費,X,1,zz\n', None),
        ('資料欄數超出表頭', H + 'A,補助款,業務費,X,1,extra\n', None),
        ('缺經費屬性', H + 'A,補助款,,X,1\n', '經費屬性'),
        ('初始預算非數字', H + 'A,補助款,業務費,X,abc\n', '數字'),
        ('初始預算負數', H + 'A,補助款,業務費,X,-5\n', '不可小於 0'),
    ]
    for name, csv, contains in cases:
        pv = c.post('/api/preview', {'project_id': PX, 'files': [Client.file('t.csv', csv)]})
        R.check(f'欄名/資料規則：{name} → 預覽報錯', bool(pv['errors']) and (contains is None or any(contains in e for e in pv['errors'])), pv['errors'])
    pv = c.post('/api/preview', {'project_id': PX, 'files': [Client.file('t.csv', ' 單位 ,經費類別,經費屬性,預算科目,初始預算,\nA,補助款,業務費,X,1,\n , ,　, ,\n​,,,,\n')]})
    R.check('表頭空白去除、無資料空白欄略過、全空白（含全形/零寬）列略過', not pv['errors'] and len(pv['rows']) == 1, pv)

    # ------------------------------------------------------------------
    R.sec('S3 預算明細手動維護')
    R.expect_error('手動新增：選項不存在被拒', c.err('budget_save', data=dict(project_id=PX, source='補助款', owner='不存在', subject='X', category='業務費', initial=1)), '單位')
    c.act('reference_save_many', project_id=PX, kind='owner', values=['甲組', '乙組'])
    c.act('reference_save_many', project_id=PX, kind='subject', values=['印刷費', '雜支'])
    R.expect_error('選項重複新增被拒', c.err('reference_save_many', project_id=PX, kind='owner', values=['甲組']), '已在管理清單')
    c.act('budget_save', data=dict(project_id=PX, source='補助款', owner='甲組', subject='印刷費', category='業務費', initial='2,000,000'))
    R.expect_error('手動新增重複預算項目', c.err('budget_save', data=dict(project_id=PX, source='補助款', owner='甲組', subject='印刷費', category='業務費', initial=1)), '已存在')
    R.expect_error('預算合計超過專案總額', c.err('budget_save', data=dict(project_id=PX, source='自籌款', owner='乙組', subject='雜支', category='業務費', initial=1000001)), '超過專案總額')
    c.act('budget_save', data=dict(project_id=PX, source='自籌款', owner='乙組', subject='雜支', category='業務費', initial=1000000))
    R.check('預算合計可等於專案總額', sum(b['initial'] for b in budgets(PX)) == 3000000)
    R.expect_error('專案總額不可低於已編列', c.err('project_save', data=dict(id=PX, name='x', code='P-REJ1', start_date='2026/01/01', end_date='2026/12/31', total_budget=2999999)), '不可低於已編列')

    # ------------------------------------------------------------------
    R.sec('S4 核銷：日期、付款分配、上限、作廢')
    PE = mkproject('P-EXP', total=100000)
    c.act('reference_save_many', project_id=PE, kind='owner', values=['甲組', '乙組'])
    c.act('reference_save_many', project_id=PE, kind='subject', values=['印刷費', '雜支', '工讀費'])
    c.act('budget_save', data=dict(project_id=PE, source='補助款', owner='甲組', subject='印刷費', category='業務費', initial=30000))
    c.act('budget_save', data=dict(project_id=PE, source='補助款', owner='乙組', subject='雜支', category='業務費', initial=20000))
    c.act('budget_save', data=dict(project_id=PE, source='自籌款', owner='甲組', subject='雜支', category='業務費', initial=10000))
    # project cap = min(sum initial 60000, total 100000) = 60000
    b1 = create_test_batch(PE, '2026/03/10', '第一批')
    def E(**kw):
        kw.setdefault('batch_id',b1)
        return dict(project_id=PE, source='補助款', owner='甲組', subject='印刷費', category='業務費', **kw)
    PB = mkproject('P-BATCH-ATOMIC', total=100)
    c.act('reference_save_many', project_id=PB, kind='owner', values=['測試組'])
    c.act('reference_save_many', project_id=PB, kind='subject', values=['測試科目'])
    c.act('budget_save', data=dict(project_id=PB, source='補助款', owner='測試組', category='業務費', subject='測試科目', initial=100))
    batch_expense=lambda **kw: dict(project_id=PB, source='補助款', owner='測試組', category='業務費', subject='測試科目', **kw)
    R.expect_error('#122 新批次明細超額時整個交易回滾', c.err('expense_save', data=batch_expense(amount=101, new_batch={'submitted_date':'2026/03/10','description':'原子批次'})), '控管額度')
    R.check('#122 超額後沒有空批次', not [b for b in c.data()['batches'] if b['project_id']==PB])
    created=c.act('expense_save', data=batch_expense(amount=50, voucher_date='', new_batch={'submitted_date':'2026/03/10','description':'原子批次'}))
    R.check('#122 首筆明細與批次同時建立', created['batch_id'] and len([b for b in c.data()['batches'] if b['project_id']==PB])==1)
    R.expect_error('#122 新批次與既有批次不可同送', c.err('expense_save', data=batch_expense(amount=1, batch_id=created['batch_id'], new_batch={})), '不可與既有批次')
    R.check('#124 有登錄日期但無憑證日期仍待核銷', next(x for x in c.data()['expenses'] if x['id']==created['id'])['voucher_date']=='')
    _, _, pending_book = c.get('/api/export-data', project_id=PB, scope='all', owner=['測試組'], format='xlsx')
    pending_sheets=xlsx_sheets(pending_book);pending_detail=list(pending_sheets['核銷彙總'].iter_rows(values_only=True))
    R.check('#124 Excel 明細狀態標示待核銷', any(row[0]=='待核銷' and row[4]=='測試組' and row[8]==50 for row in pending_detail[1:]), pending_detail[1:3])
    pb_budget=next(x for x in c.data()['budgets'] if x['project_id']==PB)
    R.check('#124 預算明細金額列入待核銷', next(row for row in pending_sheets['專案經費總表'].iter_rows(values_only=True) if row[0]=='專案合計')[8]==50 and next(row for row in pending_sheets['專案經費總表'].iter_rows(values_only=True) if row[0]=='專案合計')[7]==0, pending_sheets['專案經費總表'].max_row)
    pb_unit=next(x for x in c.data()['optionRows'] if x['project_id']==PB and x['kind']=='owner' and x['value']=='測試組')
    pb_recipient=c.act('email_recipient_save', data=dict(project_id=PB,role='manager',name='測試主管',email='batch@example.test',unit_id=pb_unit['id']))['id']
    pb_mail=c.post('/api/email/preview', {'project_id':PB,'recipient_ids':[pb_recipient],'manager_scopes':{str(pb_recipient):{'mode':'all'}},'formats':['xlsx']})
    R.check('#124 Email 明細狀態標示待核銷', '待核銷' in pb_mail['messages'][0]['html'], pb_mail['messages'][0]['html'][-500:])
    migration_app=MIGRATION_TEST_APP;migration_app.DB_PATH=srv.db
    _,email_payloads,_=migration_app.build_email_payloads(PB,[pb_recipient],{str(pb_recipient):{'mode':'all'}},['xlsx'])
    email_expense_sheet=next(sheet for sheet in email_payloads[0]['sheets'] if sheet[0]=='核銷彙總')
    R.check('#124 Email 附件明細狀態標示待核銷',any(row[0]=='待核銷' and row[8]==50 for row in email_expense_sheet[2]),email_expense_sheet[2])
    c.act('expense_save', data=batch_expense(id=created['id'],batch_id=created['batch_id'],amount=50,voucher_date='2026/03/09'))
    pb_budget=next(x for x in c.data()['budgets'] if x['project_id']==PB)
    R.check('#124 補憑證日期後轉為已核銷', next(row for row in xlsx_sheets(c.get('/api/export-data', project_id=PB, scope='all', owner=['測試組'], format='xlsx')[2])['專案經費總表'].iter_rows(values_only=True) if row[0]=='專案合計')[7:9]==(50,0), '總表已核銷/待核銷欄位')
    R.expect_error('#133 字串 ids 不可被拆成多個 ID', c.err('expense_bulk_delete', project_id=PB, ids='12'), '格式不正確')
    R.expect_error('#133 bool ids 不可轉成整數 ID', c.err('expense_bulk_delete', project_id=PB, ids=[True]), '格式不正確')
    R.expect_error('#133 浮點 ids 不可截斷成整數 ID', c.err('expense_bulk_delete', project_id=PB, ids=[1.9]), '格式不正確')
    R.expect_error('#132 新增明細不可省略批次', c.err('expense_save', data={k:v for k,v in batch_expense(amount=1).items() if k!='new_batch'}), '必須指定批次')
    c.act('expense_bulk_void', project_id=PB, ids=[created['id']], voided=True)
    second=c.act('expense_save', data=batch_expense(amount=0,batch_id=created['batch_id'],voucher_date='2026/03/09'))
    R.expect_error('#129 缺少快照不可刪除', c.err('batch_bulk_delete', project_id=PB, ids=[created['batch_id']]), '批次內容已變更')
    R.expect_error('#129 確認後批次新增明細時整批拒絕', c.err('batch_bulk_delete', project_id=PB, ids=[created['batch_id']], expected_expense_ids={str(created['batch_id']):[created['id']]}), '批次內容已變更')
    R.check('#129 快照不符不刪資料也不留紀錄', len([e for e in c.data()['expenses'] if e['project_id']==PB])==2 and not c.act('expense_delete_log',project_id=PB)['rows'])
    c.act('batch_bulk_delete', project_id=PB, ids=[created['batch_id']], expected_expense_ids={str(created['batch_id']):sorted([created['id'],second['id']])})
    R.check('#123 刪除含作廢明細的批次留下刪除紀錄', not [b for b in c.data()['batches'] if b['project_id']==PB] and any(x['original_expense_id']==created['id'] for x in c.act('expense_delete_log',project_id=PB)['rows']))
    R.expect_error('憑證日期晚於登錄日期', c.err('expense_save', data=E(amount=100, batch_id=b1, voucher_date='2026/03/11')), '憑證日期不可晚於')
    R.expect_error('憑證日期在執行期間外', c.err('expense_save', data=E(amount=100, voucher_date='2025/12/31')), '執行期間')
    R.expect_error('後端拒絕 API 直接新增空批次', c.err('batch_save', data=dict(project_id=PE, submitted_date='2027/01/01', description='x')), '新增核銷批次')
    R.expect_error('付款對象有名無金額', c.err('expense_save', data=E(amount=100, payees=[{'name': 'A', 'amount': ''}])), '同時填寫')
    R.expect_error('付款分配合計不等於核銷金額', c.err('expense_save', data=E(amount=100, payees=[{'name': 'A', 'amount': 60}, {'name': 'B', 'amount': 30}])), '必須等於')
    R.expect_error('付款對象名稱含分號', c.err('expense_save', data=E(amount=100, payees=[{'name': 'A;B', 'amount': 100}])), '分號')
    c.act('expense_save', data=E(amount=1000, batch_id=b1, voucher_date='2026/03/09', payees=[{'name': '講師甲', 'amount': 1000}, {'name': '講師乙', 'amount': 0}], note='含0元分配'))
    R.check('付款分配可為 0 元', any(p['amount'] == 0 for ps in c.data()['payees'].values() for p in ps))
    c.act('expense_save', data=E(amount=2000, batch_id=create_test_batch(PE,'','待補日期')))  # pending
    it = item(PE, '甲組', '印刷費')
    R.check('已核銷/待核銷：spent 含待核銷 3000', it['spent'] == 3000, it['spent'])
    R.expect_error('超過經費類別上限（補助款 50000）', c.err('expense_save', data=dict(project_id=PE, batch_id=create_test_batch(PE,'','測試批次'), source='補助款', owner='乙組', subject='雜支', category='業務費', amount=47001)), '經費類別')
    R.expect_error('超過單位上限（乙組 20000）', c.err('expense_save', data=dict(project_id=PE, batch_id=create_test_batch(PE,'','測試批次'), source='補助款', owner='乙組', subject='雜支', category='業務費', amount=20001)), '單位')
    R.check('新組合上限：甲組補助款業務費不得超過 30000', c.err('expense_save', data=E(amount=27001)) is not None)
    R.check('核銷至組合上限 30000 可存', c.err('expense_save', data=E(amount=27000)) is None)
    it = item(PE, '甲組', '印刷費')
    R.check('核銷後預算明細餘額為 0', it['balance'] == 0, it['balance'])
    R.expect_error('超過全專案上限 (min(預算合計,總額))', c.err('expense_save', data=dict(project_id=PE, batch_id=create_test_batch(PE,'','測試批次'), source='自籌款', owner='甲組', subject='雜支', category='業務費', amount=30001)), '全專案')
    # void / unvoid
    d = c.data(); eid = max(e['id'] for e in d['expenses'] if e['project_id'] == PE and e['amount'] == 27000)
    c.act('expense_bulk_void', project_id=PE, ids=[eid], voided=True)
    R.check('作廢後不計入 spent', item(PE, '甲組', '印刷費')['spent'] == 3000)
    c.act('expense_save', data=dict(project_id=PE, batch_id=create_test_batch(PE,'','上限測試'), source='自籌款', owner='甲組', subject='雜支', category='業務費', amount=10000))
    R.check('作廢釋放額度後可核銷他筆', True)
    c.act('expense_save', data=E(amount=27000))
    c.act('expense_save', data=dict(project_id=PE, batch_id=create_test_batch(PE,'','上限測試'), source='補助款', owner='乙組', subject='雜支', category='業務費', amount=20000))
    R.expect_error('復原作廢超過全專案上限則拒絕', c.err('expense_bulk_void', project_id=PE, ids=[eid], voided=False), '全專案')
    R.check('拒絕復原後仍維持作廢', next(e for e in c.data()['expenses'] if e['id']==eid)['voided']==1)
    # missing budget item
    R.expect_error('核銷無相符預算明細：未確認被拒', c.err('expense_save', data=dict(project_id=PE, batch_id=create_test_batch(PE,'','測試批次'), source='補助款', owner='乙組', subject='工讀費', category='人事費', amount=0)), '0 元預算明細')
    c.act('expense_save', data=dict(project_id=PE, batch_id=create_test_batch(PE,'','缺明細測試'), source='補助款', owner='乙組', subject='工讀費', category='人事費', amount=0, create_missing_budget=True))
    R.check('確認後建立 0 元預算明細', item(PE, '乙組', '工讀費', category='人事費')['initial'] == 0)
    R.expect_error('縮短專案期間與既有核銷衝突被拒', c.err('project_save', data=dict(id=PE, name='x', code='P-EXP', start_date='2026/04/01', end_date='2026/12/31', total_budget=100000)), '衝突')
    oracle_check(PE, 'P-EXP')
    PC = mkproject('P-COMBO-OVER', total=100)
    c.act('reference_save_many', project_id=PC, kind='owner', values=['甲組'])
    c.act('reference_save_many', project_id=PC, kind='subject', values=['印刷費','雜支'])
    for subject,initial in [('印刷費',40),('雜支',60)]:
        c.act('budget_save', data=dict(project_id=PC, source='補助款', owner='甲組', subject=subject, category='業務費', initial=initial))
    R.check('組合內印刷費可由雜支餘額支撐而超支', c.err('expense_save', data=dict(project_id=PC, batch_id=create_test_batch(PC,'','測試批次'), source='補助款', owner='甲組', subject='印刷費', category='業務費', amount=50)) is None)
    R.check('超支科目餘額為負且組合未超額', item(PC,'甲組','印刷費')['balance']==-10)

    # ------------------------------------------------------------------
    R.sec('S5 匯入核銷（正常 + 拒絕）')
    pv = c.post('/api/preview-expenses', {'project_id': P, 'files': [Client.file(N / '02_核銷紀錄.csv')]})
    R.check('正常核銷預覽無錯誤', not pv['errors'], pv['errors'][:3])
    R.check('正常核銷預覽 301 列', len(pv['rows']) == 301, len(pv['rows']))
    R.check('預覽不寫入', not [e for e in c.data()['expenses'] if e['project_id'] == P])
    merge_keys = {(r['batch_description'], r['submitted_date']) for r in pv['rows'] if r['batch_description'] and r['submitted_date']}
    solo = sum(1 for r in pv['rows'] if not (r['batch_description'] and r['submitted_date']))
    res = c.act('import_expenses', project_id=P, rows=pv['rows'], batch_mode='merge')
    R.check('合併批次：批次數 = 不同(說明,登錄日期) + 空白列數', res['batch_count'] == len(merge_keys) + solo, (res, len(merge_keys), solo))
    exps = [e for e in c.data()['expenses'] if e['project_id'] == P]
    R.check('匯入 301 筆核銷', len(exps) == 301, len(exps))
    R.check('含待核銷與零元', any(not e['submitted_date'] for e in exps) and any(e['amount'] == 0 for e in exps))
    oracle_check(P, 'P-MAIN 匯入核銷後')

    for fname, contains in [('02_核銷超過單位上限.csv', '單位'), ('03_核銷找不到匹配預算明細.csv', None), ('04_登錄日期超出專案期間.csv', '執行期間')]:
        code = 'P-' + fname[:2] + 'X'
        pid = mkproject(code); import_budget(pid, Client.file(N / '01_預算明細.csv'))
        pv = c.post('/api/preview-expenses', {'project_id': pid, 'files': [Client.file(X / fname)]})
        if pv['errors']:
            R.check(f'{fname} 預覽即阻擋', contains is None or any(contains in e for e in pv['errors']), pv['errors'][:3])
        else:
            msg = c.err('import_expenses', project_id=pid, rows=pv['rows'], batch_mode='separate')
            if fname.startswith('03'):
                R.check('03 找不到預算明細：預覽列出警告', bool(pv['warnings']), pv['warnings'][:2])
                R.expect_error('03 未確認時匯入被拒', msg, '找不到')
            else:
                R.expect_error(f'{fname} 匯入被拒', msg, contains)
        R.check(f'{fname} 未寫入任何核銷', not [e for e in c.data()['expenses'] if e['project_id'] == pid])
    # separate mode
    pid = c.project('P-03X')['id']
    pv = c.post('/api/preview-expenses', {'project_id': pid, 'files': [Client.file('e.csv', '登錄日期,憑證日期,經費類別,單位,經費屬性,預算科目,核銷金額,批次說明,付款對象,分配金額,備註\n2026/02/01,2026/02/01,補助款,教學發展組,業務費,印刷費,10,A,,,\n2026/02/01,2026/02/01,補助款,教學發展組,業務費,印刷費,20,A,甲；乙,5；15,\n')]})
    res = c.act('import_expenses', project_id=pid, rows=pv['rows'], batch_mode='separate')
    R.check('獨立批次模式：2 列 → 2 批次', res['batch_count'] == 2, res)
    pv = c.post('/api/preview-expenses', {'project_id': pid, 'files': [Client.file('e.csv', '登錄日期,憑證日期,經費類別,單位,經費屬性,預算科目,核銷金額,批次說明,付款對象,分配金額,備註\n2026/02/01,,補助款,教學發展組,業務費,印刷費,10,A,甲；乙,5,\n')]})
    R.check('匯入：付款對象與分配金額數量不成對被拒', bool(pv['errors']) and '成對' in pv['errors'][0], pv['errors'])

    # ------------------------------------------------------------------
    R.sec('S6 經費流用（規則、圈存、鎖定、匯入）')
    PT = mkproject('P-TR', total=100000)
    c.act('reference_save_many', project_id=PT, kind='owner', values=['甲組', '乙組'])
    c.act('reference_save_many', project_id=PT, kind='subject', values=['印刷費', '雜支', '工讀費'])
    for o, s, cat, amt in [('甲組', '印刷費', '業務費', 30000), ('甲組', '雜支', '業務費', 10000), ('乙組', '雜支', '業務費', 20000), ('甲組', '工讀費', '人事費', 5000)]:
        c.act('budget_save', data=dict(project_id=PT, source='補助款', owner=o, subject=s, category=cat, initial=amt))
    c.act('expense_save', data=dict(project_id=PT, batch_id=create_test_batch(PT,'','測試批次'), source='補助款', owner='甲組', subject='印刷費', category='業務費', amount=25000))
    T = lambda **kw: {**dict(project_id=PT, status='executed', date='2026/05/01', source='補助款', from_owner='甲組', from_subject='印刷費', from_category='業務費', to_owner='乙組', to_subject='雜支', to_category='業務費'), **kw}
    flow_limit_error=c.err('transfer_save',data=T(amount=5001))
    R.expect_error('#188 流出超過可用餘額（預算 30,000－待核銷 25,000）：不能流出：最多 5,000 元',flow_limit_error,'不能流出：最多 5,000 元，請改小金額')
    R.check('#156 科目層流出建議依照明確細節且不互相矛盾','請改小金額' in flow_limit_error and '同單位同屬性的其他科目' not in flow_limit_error,flow_limit_error)
    R.expect_error('兩側經費屬性不同', c.err('transfer_save', data=T(amount=100, to_category='人事費', to_subject='工讀費')), '必須相同')
    R.expect_error('流用日期在執行期間外', c.err('transfer_save', data=T(amount=100, date='2027/01/01')), '執行起日')
    R.expect_error('流入科目缺少預算明細（業務費＋工讀費）', c.err('transfer_save', data=T(amount=100, to_subject='工讀費')), '預算明細')
    R.expect_error('同一項目流出流入', c.err('transfer_save', data=T(amount=100, to_owner='甲組', to_subject='印刷費')), '同一')
    R.expect_error('流入單位缺明細：未確認被拒', c.err('transfer_save', data=T(amount=100, to_owner='乙組', to_subject='印刷費')), '0 元預算明細')
    c.act('transfer_save', data=T(amount=1000, to_owner='乙組', to_subject='印刷費'), confirm_missing_budget_item=True)
    R.check('確認後建立流入 0 元明細並流用', item(PT, '乙組', '印刷費')['budget'] == 1000, item(PT, '乙組', '印刷費'))
    c.act('transfer_save', data=T(amount=2000))
    R.check('跨單位跨科目流用成功；甲組印刷費流用後預算 27000', item(PT, '甲組', '印刷費')['budget'] == 27000, item(PT, '甲組', '印刷費')['budget'])
    # planned reserve
    c.act('transfer_save', data=dict(project_id=PT, status='planned', source='補助款', from_owner='甲組', from_subject='雜支', from_category='業務費', to_category='業務費', amount=8000, note='規劃'))
    R.check('規劃流用圈存 8000，可用 2000', item(PT, '甲組', '雜支')['available_balance'] == 2000, item(PT, '甲組', '雜支'))
    R.check('#155 可用餘額仍扣待核銷、流出額度不扣待核銷', item(PT,'甲組','印刷費')['available_balance']==2000 and item(PT,'甲組','印刷費')['transfer_room']==27000, item(PT,'甲組','印刷費'))
    R.check('規劃不計入流出', item(PT, '甲組', '雜支')['outgoing'] == 0)
    R.expect_error('已核銷不得占用科目規劃圈存', c.err('expense_save', data=dict(project_id=PT, batch_id=create_test_batch(PT,TODAY.isoformat(),'測試批次'), source='補助款', owner='甲組', subject='雜支', category='業務費', amount=2001, voucher_date=TODAY.isoformat())), '規劃流出')
    R.expect_error('其他規劃不得超過剩餘可圈存', c.err('transfer_save', data=dict(project_id=PT, status='planned', source='補助款', from_owner='甲組', from_subject='雜支', from_category='業務費', to_category='業務費', amount=2001)), '不能流出：最多 2,000 元，請改小金額')
    R.expect_error('預算調降不得低於圈存', c.err('budget_save', data=dict(id=item(PT, '甲組', '雜支')['id'], project_id=PT, source='補助款', owner='甲組', subject='雜支', category='業務費', initial=7999)), '規劃流出')
    R.expect_error('規劃中若有流出屬性，流入屬性必須相同', c.err('transfer_save', data=dict(project_id=PT, status='planned', source='補助款', from_owner='甲組', from_subject='雜支', from_category='業務費', to_category='人事費', amount=1)), '必須相同')
    R.check('規劃中可只填備註', c.err('transfer_save', data=dict(project_id=PT, status='planned', note='只有備註')) is None)
    # #203 存成已流用自動鎖定、規劃中不鎖；測完刪掉這筆，不影響後面金額
    c.keep_lock = True
    c.act('transfer_save', data=T(amount=100)); t203 = max((t for t in c.data()['transfers'] if t['project_id'] == PT), key=lambda t: t['id'])
    c.keep_lock = False
    R.check('#203 表單存成已流用自動鎖定', t203['locked'] == 1 and t203['status'] == 'executed', t203)
    R.check('#203 規劃中流用不鎖定', all(t['locked'] == 0 for t in c.data()['transfers'] if t['project_id'] == PT and t['status'] == 'planned'))
    R.expect_error('#203 自動鎖定後不可直接編輯', c.err('transfer_save', data=T(id=t203['id'], amount=90)), '鎖定')
    c.act('transfer_bulk_unlock', project_id=PT, ids=[t203['id']])
    r203 = c.act('transfer_bulk_delete', project_id=PT, ids=[t203['id']])
    if r203.get('confirmation_required'): c.act('transfer_bulk_delete', project_id=PT, ids=[t203['id']], confirm_overdraw=True)
    R.check('#203 解鎖後可刪除', all(t['id'] != t203['id'] for t in c.data()['transfers']))
    # lock
    tr = [t for t in c.data()['transfers'] if t['project_id'] == PT and t['status'] == 'executed' and t['amount'] == 2000][0]
    c.act('transfer_bulk_lock', project_id=PT, ids=[tr['id']])
    R.expect_error('已鎖定紀錄不可編輯', c.err('transfer_save', data=T(id=tr['id'], amount=1500)), '鎖定')
    R.expect_error('已鎖定紀錄不可刪除', c.err('transfer_bulk_delete', project_id=PT, ids=[tr['id']]), '鎖定')
    c.act('transfer_bulk_unlock', project_id=PT, ids=[tr['id']])
    # overdraw on delete: spend in 乙組雜支 beyond initial so deleting inflow overdraws
    c.act('expense_save', data=dict(project_id=PT, batch_id=create_test_batch(PT,'','測試批次'), source='補助款', owner='乙組', subject='雜支', category='業務費', amount=21500))
    # #70: deleting would break owner cap (乙組 spent 21500 vs budget 20000+1000) → reject before asking confirmation
    msg = c.err('transfer_bulk_delete', project_id=PT, ids=[tr['id']])
    R.expect_error('#70 刪除使單位總餘額為負：確認前即拒絕並指出單位「乙組」', msg, '乙組')
    msg = c.err('transfer_bulk_delete', project_id=PT, ids=[tr['id']], confirm_overdraw=True)
    R.expect_error('#70 帶 confirm_overdraw 直接送出仍拒絕', msg, '乙組')
    R.check('#70 被拒後流用紀錄仍在', any(t['id'] == tr['id'] for t in c.data()['transfers']))
    ob = [x for x in budgets(PT) if x['owner'] == '乙組']
    R.check('#70 乙組單位總可用餘額不為負', sum(x['budget'] - x['spent'] for x in ob) >= 0, (sum(x['budget'] for x in ob), sum(x['spent'] for x in ob)))
    # #70 regression: item-only overdraw (unit total still sufficient) keeps confirm → delete flow
    PO = mkproject('P-OVD', total=100000)
    c.act('reference_save_many', project_id=PO, kind='owner', values=['甲組', '乙組']); c.act('reference_save_many', project_id=PO, kind='subject', values=['印刷費', '雜支'])
    for o, s_, amt in [('甲組', '印刷費', 10000), ('乙組', '雜支', 5000), ('乙組', '印刷費', 10000)]:
        c.act('budget_save', data=dict(project_id=PO, source='補助款', owner=o, subject=s_, category='業務費', initial=amt))
    c.act('transfer_save', data=dict(project_id=PO, status='executed', date='2026/05/01', source='補助款', from_owner='甲組', from_subject='印刷費', from_category='業務費', to_owner='乙組', to_subject='雜支', to_category='業務費', amount=2000))
    c.act('expense_save', data=dict(project_id=PO, batch_id=create_test_batch(PO,'2026/05/02','測試批次'), voucher_date='2026/05/01', source='補助款', owner='乙組', subject='雜支', category='業務費', amount=6000))
    to = [t for t in c.data()['transfers'] if t['project_id'] == PO][0]
    r = c.act('transfer_bulk_delete', project_id=PO, ids=[to['id']])
    R.check('#70 回歸：僅科目透支時仍要求確認並列出透支 1,000', r.get('confirmation_required') and r['overdraws'][0]['deficit'] == 1000, r)
    R.check('#70 回歸：未確認時未刪除（試刪已回滾）', any(t['id'] == to['id'] for t in c.data()['transfers']))
    r = c.act('transfer_bulk_delete', project_id=PO, ids=[to['id']], confirm_overdraw=True)
    R.check('#70 回歸：確認後刪除成功', r.get('count') == 1 and not any(t['id'] == to['id'] for t in c.data()['transfers']), r)
    pending_delete = mkproject('P-PENDING-DELETE', total=100000)
    c.act('reference_save_many', project_id=pending_delete, kind='owner', values=['甲組', '乙組'])
    c.act('reference_save_many', project_id=pending_delete, kind='subject', values=['印刷費', '雜支'])
    for owner, subject, initial in [('甲組', '印刷費', 10000), ('乙組', '雜支', 5000), ('乙組', '印刷費', 10000)]:
        c.act('budget_save', data=dict(project_id=pending_delete, source='補助款', owner=owner, subject=subject, category='業務費', initial=initial))
    c.act('transfer_save', data=dict(project_id=pending_delete, status='executed', date='2026/05/01', source='補助款', from_owner='甲組', from_subject='印刷費', from_category='業務費', to_owner='乙組', to_subject='雜支', to_category='業務費', amount=2000))
    c.act('expense_save', data=dict(project_id=pending_delete, batch_id=create_test_batch(pending_delete,'','待核銷批次'), source='補助款', owner='乙組', subject='雜支', category='業務費', amount=6000))
    pending_transfer = next(t for t in c.data()['transfers'] if t['project_id'] == pending_delete)
    pending_result = c.act('transfer_bulk_delete', project_id=pending_delete, ids=[pending_transfer['id']])
    R.check('#155 待核銷造成科目帳面不足時刪除流用無需確認', pending_result.get('count') == 1 and not pending_result.get('confirmation_required') and not any(t['id'] == pending_transfer['id'] for t in c.data()['transfers']) and item(pending_delete, '乙組', '雜支')['company_balance'] == 5000, pending_result)
    # #77/#79/#80: planned cross-unit reservations and atomic bulk execution.
    PR = mkproject('P-BULK-XFER', total=100000)
    c.act('reference_save_many', project_id=PR, kind='owner', values=['甲組','乙組'])
    c.act('reference_save_many', project_id=PR, kind='subject', values=['印刷費','雜支'])
    c.act('reference_save_many', project_id=PR, kind='category', values=['設備費'])
    for o,s_,cat,amt in [('甲組','印刷費','業務費',100),('甲組','雜支','業務費',0),('甲組','印刷費','設備費',500)]:
        c.act('budget_save',data=dict(project_id=PR,source='補助款',owner=o,subject=s_,category=cat,initial=amt))
    c.act('transfer_save',data=dict(project_id=PR,status='planned',date='2026/06/01',source='補助款',from_owner='甲組',from_subject='印刷費',from_category='業務費',to_owner='乙組',to_subject='雜支',to_category='業務費',amount=80))
    planned=max(t['id'] for t in c.data()['transfers'] if t['project_id']==PR)
    reserved_error=c.err('expense_save',data=dict(project_id=PR, batch_id=create_test_batch(PR,'','測試批次'),source='補助款',owner='甲組',subject='雜支',category='業務費',amount=21))
    R.check('#79 跨單位圈存扣除單位核銷額度（#98 訊息變化）','規劃流出共 80 元' in reserved_error and '印刷費 → 乙組／業務費／雜支 80 元' in reserved_error and '可用 20 元' in reserved_error,reserved_error)
    R.check('#80 不同經費屬性不可挪用額度',c.err('expense_save',data=dict(project_id=PR, batch_id=create_test_batch(PR,'','測試批次'),source='補助款',owner='甲組',subject='印刷費',category='設備費',amount=501)) is not None)
    res=c.act('transfer_bulk_execute',project_id=PR,ids=[planned])
    R.check('#77 缺少流入明細時先要求確認',res.get('confirmation_required') and len(res['missing_budget_items'])==1,res)
    R.check('#77 確認前流用仍為規劃中',next(x for x in c.data()['transfers'] if x['id']==planned)['status']=='planned')
    c.keep_lock=True
    res=c.act('transfer_bulk_execute',project_id=PR,ids=[planned],confirm_missing_budget_items=True)
    c.keep_lock=False
    R.check('#77 確認後批量轉為已流用',res.get('count')==1 and next(x for x in c.data()['transfers'] if x['id']==planned)['status']=='executed',res)
    R.check('#203 批次轉為已流用自動鎖定',next(x for x in c.data()['transfers'] if x['id']==planned)['locked']==1)
    c.act('transfer_bulk_unlock',project_id=PR,ids=[planned])
    R.expect_error('#104 規則變化：同一明細在規劃儲存時即拒絕',c.err('transfer_save',data=dict(project_id=PR,status='planned',date='2026/06/02',source='補助款',from_owner='甲組',from_subject='印刷費',from_category='業務費',to_owner='甲組',to_subject='印刷費',to_category='業務費',amount=1)),'同一項目')
    c.act('transfer_save',data=dict(project_id=PR,status='planned',date='2026/06/03',source='補助款',from_owner='甲組',from_subject='印刷費',from_category='業務費',to_owner='甲組',to_subject='雜支',to_category='業務費',amount=10))
    internal=max(t['id'] for t in c.data()['transfers'] if t['project_id']==PR)
    res=c.act('transfer_bulk_execute',project_id=PR,ids=[internal])
    R.check('#77-2 不缺明細也要求確認且不寫入',res.get('confirmation_required') and res.get('missing_budget_items')==[] and next(x for x in c.data()['transfers'] if x['id']==internal)['status']=='planned',res)
    res=c.act('transfer_bulk_execute',project_id=PR,ids=[internal],confirm_missing_budget_items=True)
    R.check('#77-2 確認後才轉換',res.get('count')==1 and next(x for x in c.data()['transfers'] if x['id']==internal)['status']=='executed',res)
    c.act('transfer_save',data=dict(project_id=PR,status='planned',date='2026/06/04',source='補助款',from_owner='甲組',from_subject='印刷費',from_category='業務費',to_owner='甲組',to_subject='雜支',to_category='業務費',amount=5))
    mixed_plan=max(t['id'] for t in c.data()['transfers'] if t['project_id']==PR)
    res=c.act('transfer_bulk_execute',project_id=PR,ids=[planned,mixed_plan])
    R.check('#159 混選時已流用紀錄略過且只預覽規劃中紀錄',res.get('confirmation_required') and res.get('count')==1 and res.get('skipped_count')==1,res)
    res=c.act('transfer_bulk_execute',project_id=PR,ids=[planned,mixed_plan],confirm_missing_budget_items=True)
    R.check('#159 混選時只轉換規劃中紀錄',res.get('count')==1 and res.get('skipped_count')==1 and next(t for t in c.data()['transfers'] if t['id']==mixed_plan)['status']=='executed',res)
    res=c.act('transfer_bulk_execute',project_id=PR,ids=[planned,mixed_plan])
    R.check('#159 全部已流用時不改動',res.get('count')==0 and res.get('skipped_count')==2,res)
    c.act('transfer_bulk_lock',project_id=PR,ids=[internal])
    res=c.act('transfer_bulk_execute',project_id=PR,ids=[planned,internal,mixed_plan])
    R.check('#159 三筆已流用含一筆已鎖定仍全部略過',res.get('count')==0 and res.get('skipped_count')==3 and not res.get('blocked'),res)
    c.act('transfer_bulk_unlock',project_id=PR,ids=[internal])
    c.act('transfer_save',data=dict(project_id=PR,status='planned',date='2026/06/05',source='補助款',from_owner='甲組',from_subject='印刷費',from_category='業務費',to_owner='甲組',to_subject='雜支',to_category='業務費',amount=1))
    locked_plan=max(t['id'] for t in c.data()['transfers'] if t['project_id']==PR)
    c.act('transfer_bulk_lock',project_id=PR,ids=[locked_plan])
    res=c.act('transfer_bulk_execute',project_id=PR,ids=[planned,locked_plan])
    R.check('#159 需要轉換的已鎖定規劃仍擋下整批',any(locked_plan in group.get('ids',[]) and '已鎖定' in group['reason'] for group in res.get('blocked',[])) and res.get('skipped_count')==1 and next(t for t in c.data()['transfers'] if t['id']==locked_plan)['status']=='planned',res)
    # #151: reverse executed transfers to planned atomically, retaining source and zero-value target rows.
    P151=mkproject('P151-PLAN',total=50000)
    p151owners=['甲組','乙組','丙組','丁組','戊組','己組','庚組']
    c.act('reference_save_many',project_id=P151,kind='owner',values=p151owners)
    c.act('reference_save_many',project_id=P151,kind='subject',values=['主科目','緩衝科目'])
    for owner,subject,amount in [('甲組','主科目',500),('乙組','主科目',100),('丙組','主科目',100),('丁組','主科目',100),('己組','主科目',0),('己組','緩衝科目',100),('庚組','主科目',0),('庚組','緩衝科目',100)]:
        c.act('budget_save',data=dict(project_id=P151,source='補助款',owner=owner,subject=subject,category='業務費',initial=amount))
    def p151_transfer(from_owner,to_owner,amount,from_subject='主科目',to_subject='主科目',status='executed',confirm_missing=False):
        c.act('transfer_save',data=dict(project_id=P151,status=status,date='2026/06/01',source='補助款',from_owner=from_owner,from_subject=from_subject,from_category='業務費',to_owner=to_owner,to_subject=to_subject,to_category='業務費',amount=amount),confirm_missing_budget_item=confirm_missing)
        return next(t for t in c.data()['transfers'] if t['project_id']==P151 and t['from_owner']==from_owner and t['to_owner']==to_owner and t['amount']==amount and t['status']==status)
    p151_bc=p151_transfer('甲組','乙組',20);p151_cc=p151_transfer('甲組','丙組',30)
    p151_g=p151_transfer('甲組','庚組',15,confirm_missing=True)
    p151_g_item=next(b for b in budgets(P151) if b['owner']=='庚組' and b['subject']=='主科目')
    res=c.act('transfer_bulk_plan',project_id=P151,ids=[p151_bc['id'],p151_cc['id']])
    p151_now={t['id']:t for t in c.data()['transfers'] if t['project_id']==P151}
    R.check('#151 多筆成功轉規劃中並保留來源及金額',res.get('count')==2 and all(p151_now[t['id']]['status']=='planned' and p151_now[t['id']]['from_budget_item_id']==t['from_budget_item_id'] and p151_now[t['id']]['amount']==t['amount'] and p151_now[t['id']]['to_budget_item_id'] is None for t in (p151_bc,p151_cc)),res)
    c.act('transfer_bulk_lock',project_id=P151,ids=[p151_g['id']])
    p151_d=p151_transfer('甲組','丁組',10)
    res=c.act('transfer_bulk_plan',project_id=P151,ids=[p151_g['id'],p151_d['id']])
    p151_now={t['id']:t for t in c.data()['transfers'] if t['project_id']==P151}
    R.check('#151 已鎖定紀錄阻擋整批且列明原因',any(p151_g['id'] in x.get('ids',[]) and '已鎖定' in x['reason'] for x in res.get('blocked',[])) and all(p151_now[x['id']]['status']=='executed' for x in (p151_g,p151_d)),res)
    c.act('transfer_bulk_unlock',project_id=P151,ids=[p151_g['id']])
    res=c.act('transfer_bulk_plan',project_id=P151,ids=[p151_bc['id'],p151_d['id']])
    p151_now={t['id']:t for t in c.data()['transfers'] if t['project_id']==P151}
    R.check('#159 規劃中紀錄略過，其他紀錄轉為規劃中',res.get('count')==1 and res.get('skipped_count')==1 and p151_now[p151_bc['id']]['status']=='planned' and p151_now[p151_d['id']]['status']=='planned',res)
    res=c.act('transfer_bulk_plan',project_id=P151,ids=[p151_bc['id'],p151_d['id']])
    R.check('#159 全部已是規劃中時不改動',res.get('count')==0 and res.get('skipped_count')==2,res)
    c.act('transfer_bulk_lock',project_id=P151,ids=[p151_bc['id']])
    res=c.act('transfer_bulk_plan',project_id=P151,ids=[p151_bc['id'],p151_d['id']])
    R.check('#159 已鎖定但已是規劃中仍略過',res.get('count')==0 and res.get('skipped_count')==2 and not res.get('blocked'),res)
    c.act('transfer_bulk_unlock',project_id=P151,ids=[p151_bc['id']])
    res=c.act('transfer_bulk_plan',project_id=P151,ids=[p151_g['id']])
    p151_now={t['id']:t for t in c.data()['transfers'] if t['project_id']==P151}
    R.check('#151 0 元流入明細保留且轉換解除連結',res.get('count')==1 and p151_now[p151_g['id']]['to_budget_item_id'] is None and any(b['id']==p151_g_item['id'] and b['initial']==0 for b in budgets(P151)),res)
    res=c.act('transfer_bulk_execute',project_id=P151,ids=[p151_g['id']])
    R.check('#151 保留的 0 元明細可重新接回且要求既有確認流程',res.get('confirmation_required') and res.get('missing_budget_items')==[])
    res=c.act('transfer_bulk_execute',project_id=P151,ids=[p151_g['id']],confirm_missing_budget_items=True)
    p151_back=next(t for t in c.data()['transfers'] if t['id']==p151_g['id'])
    R.check('#151 轉回已流用接回同一筆 0 元明細',res.get('count')==1 and p151_back['to_budget_item_id']==p151_g_item['id'],(res,p151_back))

    P151CAP=mkproject('P151-CAP',total=10000)
    c.act('reference_save_many',project_id=P151CAP,kind='owner',values=['流出甲','流入乙','安全丙'])
    c.act('reference_save_many',project_id=P151CAP,kind='subject',values=['科目'])
    for owner,amount in [('流出甲',100),('流入乙',0),('安全丙',100)]:c.act('budget_save',data=dict(project_id=P151CAP,source='補助款',owner=owner,subject='科目',category='業務費',initial=amount))
    for target,amount in [('流入乙',40),('安全丙',10)]:c.act('transfer_save',data=dict(project_id=P151CAP,status='executed',date='2026/06/01',source='補助款',from_owner='流出甲',from_subject='科目',from_category='業務費',to_owner=target,to_subject='科目',to_category='業務費',amount=amount))
    p151cap_rows=[t for t in c.data()['transfers'] if t['project_id']==P151CAP]
    p151_bad=next(t for t in p151cap_rows if t['to_owner']=='流入乙');p151_safe=next(t for t in p151cap_rows if t['to_owner']=='安全丙')
    # #187：流入端日期空白的核銷可由規劃流入支應，故改用日期齊全的核銷驗證「仍要擋下」
    c.act('expense_save',data=dict(project_id=P151CAP,batch_id=create_test_batch(P151CAP,'2026/06/02','流入端核銷'),source='補助款',owner='流入乙',subject='科目',category='業務費',amount=40,voucher_date='2026/06/02'))
    res=c.act('transfer_bulk_plan',project_id=P151CAP,ids=[p151_bad['id'],p151_safe['id']])
    p151cap_now={t['id']:t for t in c.data()['transfers'] if t['project_id']==P151CAP}
    R.check('#151 流入端組合額度不足只指出肇因紀錄且整批回滾',res.get('blocked') and res['blocked'][0].get('ids')==[p151_bad['id']] and '同單位同屬性' in res['blocked'][0]['reason'] and all(p151cap_now[t['id']]['status']=='executed' for t in (p151_bad,p151_safe)),res)

    P159=mkproject('P159-GROUPED',total=1000)
    c.act('reference_save_many',project_id=P159,kind='owner',values=['流出組','流入組'])
    c.act('reference_save_many',project_id=P159,kind='subject',values=['來源科目','承接科目','緩衝科目'])
    for owner,subject,amount in [('流出組','來源科目',300),('流入組','承接科目',0),('流入組','緩衝科目',50)]:
        c.act('budget_save',data=dict(project_id=P159,source='補助款',owner=owner,subject=subject,category='業務費',initial=amount))
    for day in (1,2,3):
        c.act('transfer_save',data=dict(project_id=P159,status='executed',date=f'2026/06/{day:02d}',source='補助款',from_owner='流出組',from_subject='來源科目',from_category='業務費',to_owner='流入組',to_subject='承接科目',to_category='業務費',amount=30))
    # #187：改用日期齊全的核銷，日期空白的核銷可由規劃流入支應
    c.act('expense_save',data=dict(project_id=P159,batch_id=create_test_batch(P159,'2026/06/04','已核銷批次'),source='補助款',owner='流入組',subject='承接科目',category='業務費',amount=90,voucher_date='2026/06/04'))
    p159_ids=[t['id'] for t in c.data()['transfers'] if t['project_id']==P159]
    res=c.act('transfer_bulk_plan',project_id=P159,ids=p159_ids)
    R.check('#159 同一控管組不足時原因只出現一次且列出三筆',len(res.get('blocked',[]))==1 and set(res['blocked'][0]['ids'])==set(p159_ids) and '同單位同屬性「流入組／補助款／業務費」' in res['blocked'][0]['reason'] and '40 元' in res['blocked'][0]['advice'],res)

    P151OD=mkproject('P151-ITEM-OD',total=10000)
    c.act('reference_save_many',project_id=P151OD,kind='owner',values=['來源單位','承接單位'])
    c.act('reference_save_many',project_id=P151OD,kind='subject',values=['流入科目','緩衝科目'])
    for owner,subject,amount in [('來源單位','流入科目',100),('承接單位','流入科目',0),('承接單位','緩衝科目',100)]:c.act('budget_save',data=dict(project_id=P151OD,source='補助款',owner=owner,subject=subject,category='業務費',initial=amount))
    c.act('transfer_save',data=dict(project_id=P151OD,status='executed',date='2026/06/01',source='補助款',from_owner='來源單位',from_subject='流入科目',from_category='業務費',to_owner='承接單位',to_subject='流入科目',to_category='業務費',amount=20))
    p151od=next(t for t in c.data()['transfers'] if t['project_id']==P151OD)
    c.act('expense_save',data=dict(project_id=P151OD,batch_id=create_test_batch(P151OD,'2026/06/02','個別明細透支'),voucher_date='2026/06/01',source='補助款',owner='承接單位',subject='流入科目',category='業務費',amount=20))
    res=c.act('transfer_bulk_plan',project_id=P151OD,ids=[p151od['id']]);p151od_before=next(t for t in c.data()['transfers'] if t['id']==p151od['id'])
    R.check('#151 個別透支先回報前後餘額且預覽不寫入',res.get('confirmation_required') and res['overdraws'][0]['before_balance']==0 and res['overdraws'][0]['after_balance']==-20 and p151od_before['status']=='executed',res)
    res=c.act('transfer_bulk_plan',project_id=P151OD,ids=[p151od['id']],confirm_overdraw=True)
    R.check('#151 明確確認後才寫入個別透支轉換',res.get('count')==1 and next(t for t in c.data()['transfers'] if t['id']==p151od['id'])['status']=='planned',res)

    P151PENDING=mkproject('P151-PENDING-PLAN',total=10000)
    c.act('reference_save_many',project_id=P151PENDING,kind='owner',values=['來源單位','承接單位'])
    c.act('reference_save_many',project_id=P151PENDING,kind='subject',values=['流入科目','緩衝科目'])
    for owner,subject,amount in [('來源單位','流入科目',100),('承接單位','流入科目',0),('承接單位','緩衝科目',100)]:
        c.act('budget_save',data=dict(project_id=P151PENDING,source='補助款',owner=owner,subject=subject,category='業務費',initial=amount))
    c.act('transfer_save',data=dict(project_id=P151PENDING,status='executed',date='2026/06/01',source='補助款',from_owner='來源單位',from_subject='流入科目',from_category='業務費',to_owner='承接單位',to_subject='流入科目',to_category='業務費',amount=20))
    pending_plan=next(t for t in c.data()['transfers'] if t['project_id']==P151PENDING)
    c.act('expense_save',data=dict(project_id=P151PENDING,batch_id=create_test_batch(P151PENDING,'','待核銷批次'),source='補助款',owner='承接單位',subject='流入科目',category='業務費',amount=20))
    pending_plan_result=c.act('transfer_bulk_plan',project_id=P151PENDING,ids=[pending_plan['id']])
    pending_plan_saved=next(t for t in c.data()['transfers'] if t['id']==pending_plan['id'])
    R.check('#155 只有待核銷造成帳面不足時轉為規劃中不需確認',pending_plan_result.get('count')==1 and not pending_plan_result.get('confirmation_required') and pending_plan_saved['status']=='planned',pending_plan_result)

    P151CHAIN=mkproject('P151-CHAIN',total=10000)
    c.act('reference_save_many',project_id=P151CHAIN,kind='owner',values=['起點甲','中繼乙','終點丙'])
    c.act('reference_save_many',project_id=P151CHAIN,kind='subject',values=['科目','緩衝科目'])
    for owner,subject,amount in [('起點甲','科目',100),('中繼乙','科目',0),('中繼乙','緩衝科目',100),('終點丙','科目',100)]:c.act('budget_save',data=dict(project_id=P151CHAIN,source='補助款',owner=owner,subject=subject,category='業務費',initial=amount))
    c.act('transfer_save',data=dict(project_id=P151CHAIN,status='executed',date='2026/06/01',source='補助款',from_owner='起點甲',from_subject='科目',from_category='業務費',to_owner='中繼乙',to_subject='科目',to_category='業務費',amount=30))
    p151first=next(t for t in c.data()['transfers'] if t['project_id']==P151CHAIN)
    c.act('transfer_save',data=dict(project_id=P151CHAIN,status='planned',date='2026/06/02',source='補助款',from_owner='中繼乙',from_subject='科目',from_category='業務費',to_owner='終點丙',to_subject='科目',to_category='業務費',amount=10))
    res=c.act('transfer_bulk_plan',project_id=P151CHAIN,ids=[p151first['id']])
    p151chain_rows=[t for t in c.data()['transfers'] if t['project_id']==P151CHAIN]
    R.check('#151 連續流用的流入明細被後續規劃圈存時拒絕並定位首筆',res.get('blocked') and res['blocked'][0].get('ids')==[p151first['id']] and '規劃流出' in res['blocked'][0]['reason'] and all(t['status']==('executed' if t['id']==p151first['id'] else 'planned') for t in p151chain_rows),res)
    r = c.act('transfer_bulk_delete', project_id=PT, ids=[])
    R.check('空清單刪除不出錯', r.get('count') == 0, r)
    oracle_check(PO, 'P-OVD')
    oracle_check(PT, 'P-TR')
    # flow report
    fr = json.loads(c.get('/api/flow-report', project_id=PT, date_from='2026/01/01', date_to='2026/12/31')[2])
    chg = {(r['source'], r['subject']): r['change'] for r in fr['rows']}
    exp = {}
    for t in [t for t in c.data()['transfers'] if t['project_id'] == PT and t['status'] == 'executed']:
        exp[(t['source'], t['from_subject'])] = exp.get((t['source'], t['from_subject']), 0) - t['amount']
        exp[(t['source'], t['to_subject'])] = exp.get((t['source'], t['to_subject']), 0) + t['amount']
    exp = {k: v for k, v in exp.items() if v}
    R.check('流用科目變更查詢：科目淨變動與流用紀錄重算一致', chg == exp, (fr['rows'], exp))
    c.act('transfer_save', data=T(amount=500, date='2026/06/15'))
    fr = json.loads(c.get('/api/flow-report', project_id=PT, date_from='2026/06/01', date_to='2026/06/30')[2])
    R.check('流用查詢依日期區間（僅 6 月 500 元）', {(r['subject'], r['change']) for r in fr['rows']} == {('印刷費', -500), ('雜支', 500)}, fr['rows'])
    st, h, b = c.get('/api/flow-report', project_id=PT, date_from='2026/13/01', date_to='2026/12/31')
    R.check('流用查詢驗證日期格式', st == 400, b[:200])
    st, h, b = c.get('/api/export', kind='flowchanges', project_id=PT, date_from='2026/01/01', date_to='2026/12/31')
    sh = xlsx_sheets(b)
    R.check('#105 流用科目變更匯出含明細工作表（#195 狀態在第一欄）', set(sh) == {'總表', '補助款', '流用紀錄'} and list(sh['流用紀錄'].iter_rows(values_only=True))[0][0] == '狀態', list(sh))
    last = list(sh['總表'].iter_rows(values_only=True))[-1]
    R.check('總表最後一列為合計且增減和為 0', last[0] == '合計' and last[5] == 0, last)
    # transfer import
    pid = mkproject('P-TRIMP')
    import_budget(pid, Client.file(N / '01_預算明細.csv'))
    pv = c.post('/api/preview-expenses', {'project_id': pid, 'files': [Client.file(N / '02_核銷紀錄.csv')]}); c.act('import_expenses', project_id=pid, rows=pv['rows'], batch_mode='merge')
    for fname, contains in [('05_流用超過科目可用餘額.csv', '不能流出：最多 19,627 元'), ('06_流用缺少經費屬性.csv', '經費屬性')]:
        pv = c.post('/api/preview-transfers', {'project_id': pid, 'files': [Client.file(X / fname)]})
        R.check(f'{fname} 預覽阻擋', bool(pv['errors']) and any(contains in e for e in pv['errors']), pv['errors'][:3])
    pv = c.post('/api/preview-transfers', {'project_id': pid, 'files': [Client.file(N / '03_經費流用.csv')]})
    R.check('#72 正常流用預覽 120 列且無錯誤', not pv['errors'] and len(pv['rows']) == 120, (pv['errors'][:3], len(pv['rows'])))
    if not pv['errors']:
        missing = any(r.get('missing_budget_item') for r in pv['rows'])
        c.keep_lock = True
        res = c.act('import_transfers', project_id=pid, rows=pv['rows'], confirm_missing_budget_items=True)
        c.keep_lock = False
        R.check('#72 正常流用匯入 120 筆', res['count'] == 120, res)
        R.check('#72 確認後不需建立新的 0 元明細（流入明細都已存在）', res.get('created_budget_count') == 0, res)
        R.check('#203 匯入流用自動鎖定、狀態已流用', all(t['locked'] == 1 and t['status'] == 'executed' for t in c.data()['transfers'] if t['project_id'] == pid))
        c.act('transfer_bulk_unlock', project_id=pid, ids=[t['id'] for t in c.data()['transfers'] if t['project_id'] == pid])
        neg = [b for b in budgets(pid) if b['subject'] == '講座鐘點費']
        R.check('#72 README：講座鐘點費專案彙總流用後預算低於核銷（科目超支）', sum(b['budget'] for b in neg) < sum(b['spent'] for b in neg), (sum(b['budget'] for b in neg), sum(b['spent'] for b in neg)))
        oracle_check(pid, 'P-TRIMP 正常三檔匯入後')
    pv2 = c.post('/api/preview-transfers', {'project_id': PT, 'files': [Client.file('t.csv', '流用日期,經費類別,流出單位,流出經費屬性,流出預算科目,流入單位,流入經費屬性,流入預算科目,流用金額,備註\n2026/06/01,補助款,甲組,業務費,印刷費,乙組,業務費,雜支,10,x\n2026/06/01,補助款,甲組,業務費,印刷費,乙組,業務費,雜支,10,x\n')]})
    R.check('流用匯入：重複內容提示（不自動略過）',
            [d['row'] for d in pv2['duplicates']] == [2]
            and pv2['duplicates'][0]['matches'] == [{'file': 't.csv', 'row': 2}]
            and len(pv2['rows']) == 2, pv2)
    date_pid = mkproject('P-TR-DATES', total=100)
    c.act('reference_save_many', project_id=date_pid, kind='owner', values=['日期組'])
    c.act('reference_save_many', project_id=date_pid, kind='subject', values=['來源科目', '流入科目'])
    for subject, initial in [('來源科目', 100), ('流入科目', 0)]:
        c.act('budget_save', data=dict(project_id=date_pid, source='補助款', owner='日期組', category='業務費', subject=subject, initial=initial))
    date_csv = ('流用日期,經費類別,流出單位,流出經費屬性,流出預算科目,流入單位,流入經費屬性,流入預算科目,流用金額,備註\n'
                '2026/03/08,補助款,日期組,業務費,來源科目,日期組,業務費,流入科目,10,第一筆\n'
                '2026/03/09,補助款,日期組,業務費,來源科目,日期組,業務費,流入科目,20,第二筆\n')
    date_preview = c.post('/api/preview-transfers', {'project_id': date_pid, 'files': [Client.file('dates.csv', date_csv)]})
    R.check('#155 不同日期流用預覽通過', not date_preview['errors'] and len(date_preview['rows']) == 2, date_preview['errors'])
    if not date_preview['errors']:
        imported = c.act('import_transfers', project_id=date_pid, rows=date_preview['rows'])
        actual_dates = sorted((t['date'], t['amount']) for t in c.data()['transfers'] if t['project_id'] == date_pid)
        R.check('#155 流用匯入保留每筆日期', imported['count'] == 2 and actual_dates == [('2026-03-08', 10), ('2026-03-09', 20)], actual_dates)

    # ------------------------------------------------------------------
    R.sec('S7 相依資料刪除')
    imp = c.act('deletion_impact', project_id=PE, entity='option', ids=[next(r['id'] for r in c.data()['optionRows'] if r['project_id'] == PE and r['kind'] == 'owner' and r['value'] == '甲組')])
    R.check('刪除有核銷的單位：不可刪除並列出核銷', not imp['deletable'] and imp['counts']['expenses'] > 0, imp['blocking'])
    R.expect_error('刪除有核銷的單位被後端阻擋', c.err('reference_bulk_delete', project_id=PE, ids=[imp['selected'][0]['id']]), '無法刪除')
    PD = mkproject('P-DEL', total=1000)
    c.act('reference_save_many', project_id=PD, kind='owner', values=['丙組']); c.act('reference_save_many', project_id=PD, kind='subject', values=['雜支'])
    c.act('budget_save', data=dict(project_id=PD, source='補助款', owner='丙組', subject='雜支', category='業務費', initial=500))
    c.act('rule_save_many', project_id=PD, rules=[{'source': '補助款', 'category': '業務費', 'subject': '雜支'}])
    units = c.data()['optionRows']
    oid = next(r['id'] for r in units if r['project_id'] == PD and r['kind'] == 'subject' and r['value'] == '雜支')
    imp = c.act('deletion_impact', project_id=PD, entity='option', ids=[oid])
    R.check('僅有預算/估算時可刪除並列出將一併刪除', imp['deletable'] and imp['counts']['budgets'] == 1 and imp['counts']['estimate_rules'] == 1, imp['counts'])
    c.act('reference_bulk_delete', project_id=PD, ids=[oid])
    d = c.data()
    R.check('刪除選項後連帶刪除預算明細與估算設定', not [b for b in d['budgets'] if b['project_id'] == PD] and not [r for r in d['rules'] if r['project_id'] == PD])
    R.check('刪除下游不會反向刪除其他選項（丙組仍在）', '丙組' in d['options'][str(PD)]['owner'])

    # ------------------------------------------------------------------
    R.sec('S8 匯出（Excel / Markdown / PDF / 首頁清單）')
    st, h, b = c.get('/api/export-data', project_id=P, scope='all', format='xlsx', owner=['教學發展組', '社區共創組'])
    R.check('專案匯出 xlsx 200', st == 200, b[:200])
    sh = xlsx_sheets(b); names = list(sh)
    R.check('含專案經費總表、核銷彙總、流用紀錄、各單位三表', {'專案經費總表', '核銷彙總', '流用紀錄', '教學發展組_經費', '教學發展組_核銷', '教學發展組_流用紀錄'} <= set(names), names)
    ws = sh['專案經費總表']; rows = table_rows(ws, values_only=False)
    total_row = rows[-1]
    R.check('總表最後列為專案合計', total_row[0].value == '專案合計', total_row[0].value)
    d = c.data(); pb = [x for x in d['budgets'] if x['project_id'] == P]; pe = [x for x in d['expenses'] if x['project_id'] == P and not x['voided']]
    conf = sum(x['amount'] for x in pe if x['submitted_date']); pend = sum(x['amount'] for x in pe if not x['submitted_date'])
    R.check('合計：初始/已核銷/待核銷/帳面餘額與 DB 一致', [total_row[i].value for i in (3, 7, 8, 9)] == [sum(x['initial'] for x in pb), conf, pend, sum(x['budget'] for x in pb) - conf - pend], [total_row[i].value for i in (3, 7, 8, 9)])
    cell = total_row[3]
    R.check('Excel 金額為數值、格式 #,##0、靠右', isinstance(cell.value, (int, float)) and '#,##0' in cell.number_format and cell.alignment.horizontal == 'right', (type(cell.value), cell.number_format, cell.alignment.horizontal))
    kr = list(sh['核銷彙總'].iter_rows(values_only=False))
    kh = [x.value for x in kr[0]]
    order_keys = [((r[kh.index('登錄日期')].value or '9999/99/99'), r[kh.index('批次說明')].value or '') for r in kr[1:]]
    R.check('#192 核銷彙總：先依登錄日期（未填排最後）、再依批次說明排序', order_keys == sorted(order_keys), order_keys[:5])
    pend_cell = next(r for r in kr[1:] if r[0].value == '待核銷')[kh.index('核銷金額')]
    R.check('待核銷列於 Excel 深紅粗體', pend_cell.font.b and (pend_cell.font.color.rgb or '').endswith('8B0000'), (pend_cell.font.b, pend_cell.font.color.rgb if pend_cell.font.color else None))
    unit_ws = table_rows(sh['教學發展組_經費'])
    ub = [x for x in pb if x['owner'] == '教學發展組']
    R.check('單位工作表合計 = 該單位流用後預算', unit_ws[-1][0] == '單位合計' and unit_ws[-1][3] == sum(x['budget'] for x in ub), (unit_ws[-1], sum(x['budget'] for x in ub)))
    st, h, b = c.get('/api/export-data', project_id=P, scope='all', format='md', owner=['教學發展組'])
    md = b.decode('utf-8-sig')
    tl = next((l for l in md.splitlines() if l.startswith('| 專案合計')), '')
    R.check('#200-H Markdown 匯出含合計列且金額加千分位', f'| {int(sum(x["initial"] for x in pb)):,} |' in tl, tl)
    st, h, b = c.get('/api/export-data', project_id=P, scope='owners', format='xlsx', mode='separate', owner=['教學發展組', '社區共創組'])
    z = zipfile.ZipFile(io.BytesIO(b))
    R.check('單位分檔匯出為 zip，每單位一檔', sorted(z.namelist()) == ['教學發展組.xlsx', '社區共創組.xlsx'], z.namelist())
    st, h, b = c.get('/api/export-data', project_id=P, scope='all', format='pdf', owner=['教學發展組'])
    R.check('PDF 匯出 200 且為 PDF', st == 200 and b[:4] == b'%PDF', (st, b[:20]))
    if st == 200:
        pages = pdf_text(b)
        R.check('PDF 各區段頁碼重新起算（出現多個「第 1 頁」或 1/ 開頭）', sum(1 for t in pages if ('1 /' in t or '第 1 頁' in t or '1/' in t)) >= 2, [t[-60:] for t in pages[:4]])
        R.check('PDF 金額含千分位', '3,000,000' in ''.join(pages), '')
        R.check('#152 一般 PDF 不標示對帳報表', '對帳報表' not in ''.join(pages))
    st, h, b = c.get('/api/export-data', project_id=P, scope='all', format='xlsx', report_type='reconciliation', owner=['教學發展組'])
    rec = xlsx_sheets(b) if st == 200 else {}
    rec_total = table_rows(rec['專案經費總表'])[-1] if rec else ()
    rec_headers = [cell.value for cell in rec['專案經費總表'][1]] if rec else []
    R.check('#152 對帳 Excel 使用對帳欄位且移除待核銷／可用餘額', st == 200 and '對帳餘額' in rec_headers and '待核銷' not in rec_headers and '可用餘額' not in rec_headers, rec_headers)
    R.check('#152 對帳總額只扣已核銷且檔名標示對帳', bool(rec_total) and rec_total[0] == '專案合計' and rec_total[8] == rec_total[6] - rec_total[7] and '對帳' in unquote(h.get('Content-Disposition', '')), (rec_total, h.get('Content-Disposition')))
    def valid_report_date(value):
        try: return date.fromisoformat(value).isoformat() == value
        except (TypeError, ValueError): return False
    reconciliation_expenses=[x for x in d['expenses'] if x['project_id']==P and not x['voided'] and valid_report_date(x.get('submitted_date')) and valid_report_date(x.get('voucher_date')) and x['submitted_date']<=TODAY.isoformat()]
    reconciliation_transfers=[x for x in d['transfers'] if x['project_id']==P and x['status']=='executed']
    unit_reconciliation_expenses=[x for x in reconciliation_expenses if x['owner']=='教學發展組']
    unit_reconciliation_transfers=[x for x in reconciliation_transfers if x['from_owner']=='教學發展組' or x['to_owner']=='教學發展組']
    rec_expenses=list(rec['核銷彙總'].iter_rows(values_only=True));rec_transfers=list(rec['流用紀錄'].iter_rows(values_only=True))
    rec_unit_expenses=list(rec['教學發展組_核銷'].iter_rows(values_only=True));rec_unit_transfers=list(rec['教學發展組_流用紀錄'].iter_rows(values_only=True))
    R.check('#152 對帳專案核銷列只含有效已核銷且移除狀態欄', '狀態' not in rec_expenses[0] and len(rec_expenses)-1==len(reconciliation_expenses), (rec_expenses[0],len(rec_expenses)-1,len(reconciliation_expenses)))
    R.check('#152 對帳專案流用列只含已流用且移除狀態欄', '狀態' not in rec_transfers[0] and len(rec_transfers)-1==len(reconciliation_transfers), (rec_transfers[0],len(rec_transfers)-1,len(reconciliation_transfers)))
    R.check('#152 對帳單位核銷與流用列篩選正確', '狀態' not in rec_unit_expenses[0] and len(rec_unit_expenses)-1==len(unit_reconciliation_expenses) and '狀態' not in rec_unit_transfers[0] and len(rec_unit_transfers)-1==len(unit_reconciliation_transfers), (rec_unit_expenses[0],len(rec_unit_expenses)-1,len(unit_reconciliation_expenses),rec_unit_transfers[0],len(rec_unit_transfers)-1,len(unit_reconciliation_transfers)))
    st, h, b = c.get('/api/export-data', project_id=P, scope='owners', format='xlsx', mode='separate', report_type='reconciliation', owner=['教學發展組'])
    rec_zip = zipfile.ZipFile(io.BytesIO(b)) if st == 200 else None
    R.check('#152 對帳單位分檔 ZIP 與內含活頁簿名稱皆標示對帳', st == 200 and '對帳' in unquote(h.get('Content-Disposition', '')) and rec_zip.namelist() == ['教學發展組_對帳.xlsx'], (h.get('Content-Disposition'), rec_zip.namelist() if rec_zip else []))
    st, h, b = c.get('/api/export-data', project_id=P, scope='all', format='md', report_type='reconciliation', owner=['教學發展組'])
    rec_md = b.decode('utf-8-sig'); rec_md_tables = '\n'.join(line for line in rec_md.splitlines() if not line.startswith('- '))
    R.check('#152 對帳 Markdown 欄名、核銷篩選與檔名', st == 200 and '對帳餘額' in rec_md and '真實執行率（%）' in rec_md and '待核銷' not in rec_md_tables and '對帳' in unquote(h.get('Content-Disposition', '')), h.get('Content-Disposition'))
    R.check('#152 對帳 Markdown 檔頭明確標示報表類型', rec_md.splitlines()[0].endswith('對帳報表'), rec_md.splitlines()[0])
    st, h, b = c.get('/api/export-data', project_id=P, scope='all', format='pdf', report_type='reconciliation', owner=['教學發展組'])
    reconciliation_pdf_text=''.join(pdf_text(b)) if st==200 and b[:4]==b'%PDF' else ''
    R.check('#152 對帳 PDF 產生且有對帳欄位與檔名', bool(reconciliation_pdf_text) and '對帳' in unquote(h.get('Content-Disposition', '')) and '對帳餘額' in reconciliation_pdf_text, (st, h.get('Content-Disposition')))
    R.check('#152 對帳 PDF 各段標題明確標示報表類型', '對帳報表' in reconciliation_pdf_text, reconciliation_pdf_text[:250])
    st, h, b = c.get('/api/export-data', project_id=P, scope='owners', format='xlsx')
    R.check('單位匯出未選單位 → 400', st == 400, b[:200])
    # homepage export with status-dependent projects
    def d_(x): return x.strftime('%Y/%m/%d')
    mkproject('H-FUT', start=d_(TODAY + timedelta(days=30)), end=d_(TODAY + timedelta(days=400)), total=0)
    mkproject('H-DONE', start='2024/01/01', end=d_(TODAY - timedelta(days=1)), total=100)
    mkproject('H-ACT', start=d_(TODAY), end=d_(TODAY), total=100)
    for status, must, mustnot in [('active', 'H-ACT', 'H-DONE'), ('future', 'H-FUT', 'H-ACT'), ('done', 'H-DONE', 'H-FUT')]:
        st, h, b = c.get('/api/export-projects', status=status, format='xlsx')
        rows = list(list(xlsx_sheets(b).values())[0].iter_rows(values_only=True))
        codes = [r[1] for r in rows[1:]]
        R.check(f'首頁匯出 {status}：含 {must} 不含 {mustnot}（邊界：今日起訖=執行中，昨日結束=已完成）', must in codes and mustnot not in codes, codes)
    st, h, b = c.get('/api/export-projects', status='future', format='md')
    md = b.decode('utf-8-sig'); line = next(l for l in md.splitlines() if 'H-FUT' in l)
    R.check('經費總額 0 時執行率顯示「—」', line.count('—') >= 2, line)
    st, h, b = c.get('/api/export-projects', status='active', format='xlsx')
    rows = list(list(xlsx_sheets(b).values())[0].iter_rows(values_only=True))
    pm = next(r for r in rows if r[1] == 'P-MAIN')
    allx = [x for x in c.data()['expenses'] if x['project_id'] == P and not x['voided']]
    R.check('首頁真實/預估執行率計算正確', abs(pm[6] - round(sum(x['amount'] for x in allx if x['submitted_date']) / 3000000 * 100, 1)) < 0.05 and abs(pm[7] - round(sum(x['amount'] for x in allx) / 3000000 * 100, 1)) < 0.05, pm)
    st, h, b = c.get('/api/export-projects', status='bogus', format='xlsx')
    R.check('不支援的狀態 → 400', st == 400)

    # ------------------------------------------------------------------
    R.sec('S9 Email 經費報告（假 SMTP）')
    try: c.post('/api/email/smtp-test', {'to': 'a@example.test'}); R.check('未設寄件設定時測試寄信應被拒', False)
    except ApiError as e: R.check('未設寄件設定時測試寄信被拒', '寄件設定' in e.body, e.body)
    R.expect_error('不需登入的 SMTP 首次儲存需輸入密碼（第 73 項決定維持）', c.err('email_smtp_save', data=dict(host='127.0.0.1', port=SMTP_PORT, security='none', username='', sender_email='sender@example.test', sender_name='經費系統')), '密碼')
    c.act('email_smtp_save', data=dict(host='127.0.0.1', port=SMTP_PORT, security='none', username='', sender_email='sender@example.test', sender_name='經費系統', password='dummy'))
    R.check('密碼存入憑證區（記憶體 keyring）', c.data()['email_config'].get('credential_saved') is True, c.data()['email_config'])
    unit_rows = {r['value']: r['id'] for r in c.data()['optionRows'] if r['project_id'] == P and r['kind'] == 'owner'}
    r1 = c.act('email_recipient_save', data=dict(project_id=P, role='unit', name='教學窗口', email='unit1@example.test', unit_id=unit_rows['教學發展組']))['id']
    r2 = c.act('email_recipient_save', data=dict(project_id=P, role='manager', name='主管', email='boss@example.test', unit_id=unit_rows['社區共創組']))['id']
    r3 = c.act('email_recipient_save', data=dict(project_id=P, role='unit', name='會失敗', email='fail@example.test', unit_id=unit_rows['數位學習組']))['id']
    R.expect_error('收件人 Email 格式驗證', c.err('email_recipient_save', data=dict(project_id=P, role='unit', name='x', email='bad', unit_id=unit_rows['教學發展組'])), 'Email')
    R.expect_error('收件人必須選所屬單位', c.err('email_recipient_save', data=dict(project_id=P, role='unit', name='x', email='x@example.test', unit_id=0)), '所屬單位')
    try:
        c.post('/api/email/preview', {'project_id': P, 'recipient_ids': [r2], 'manager_scopes': {}, 'formats': ['xlsx']}); R.check('主管未選範圍應被拒', False)
    except ApiError as e: R.check('主管未選資料範圍 → 拒絕', '範圍' in e.body, e.body)
    pv = c.post('/api/email/preview', {'project_id': P, 'recipient_ids': [r1, r2, r3], 'manager_scopes': {str(r2): {'mode': 'selected', 'unit_ids': [unit_rows['社區共創組'], unit_rows['數位學習組']]}}, 'formats': ['xlsx', 'md', 'pdf']})
    R.check('預覽 3 封郵件', len(pv['messages']) == 3, len(pv['messages']))
    R.check('預覽不寄信', not smtp.messages())
    um = next(m for m in pv['messages'] if m['recipient_id'] == r1)
    R.check('單位收件人只收到所屬單位工作表（#195 不再附餘額說明工作表）', '餘額說明' not in um['sheet_names'] and any(s.startswith('教學發展組') for s in um['sheet_names']) and all(s.startswith('教學發展組') for s in um['sheet_names']), um['sheet_names'])
    mm = next(m for m in pv['messages'] if m['recipient_id'] == r2)
    R.check('主管「摘要＋指定單位」含總表與指定兩單位', '專案經費總表' in mm['sheet_names'] and any(s.startswith('數位學習組') for s in mm['sheet_names']) and not any(s.startswith('教學發展組') for s in mm['sheet_names']), mm['sheet_names'])
    rate_pid = mkproject('P-RATE', total=400)
    c.act('reference_save_many', project_id=rate_pid, kind='owner', values=['比率組'])
    c.act('reference_save_many', project_id=rate_pid, kind='subject', values=['雜支'])
    c.act('budget_save', data=dict(project_id=rate_pid, source='補助款', owner='比率組', category='業務費', subject='雜支', initial=400))
    rate_batch = create_test_batch(rate_pid, '2026/03/10', '比率測試')
    c.act('expense_save', data=dict(project_id=rate_pid, batch_id=rate_batch, source='補助款', owner='比率組', category='業務費', subject='雜支', amount=49, voucher_date='2026/03/09'))
    rate_data = c.data()
    rate_project = next(p for p in rate_data['projects'] if p['id'] == rate_pid)
    rate_expense = next(e for e in rate_data['expenses'] if e['project_id'] == rate_pid)
    R.check('#85 /api/data 提供 49／400 且登錄日期有效', rate_project['total_budget'] == 400 and rate_expense['amount'] == 49 and rate_expense['submitted_date'] == '2026-03-10')
    _, _, rate_xlsx = c.get('/api/export-projects', status='all', format='xlsx')
    rate_rows = list(list(xlsx_sheets(rate_xlsx).values())[0].iter_rows(values_only=True))
    rate_export = next(row for row in rate_rows if row[1] == 'P-RATE')
    R.check('#85 #179 專案匯出真實與預估執行率均為 12.25（兩位小數）', rate_export[6] == 12.25 and rate_export[7] == 12.25, rate_export)
    rate_unit_id = next(row['id'] for row in rate_data['optionRows'] if row['project_id'] == rate_pid and row['kind'] == 'owner' and row['value'] == '比率組')
    rate_recipient = c.act('email_recipient_save', data=dict(project_id=rate_pid, role='manager', name='比率主管', email='rate@example.test', unit_id=rate_unit_id))['id']
    rate_preview = c.post('/api/email/preview', {'project_id': rate_pid, 'recipient_ids': [rate_recipient], 'manager_scopes': {str(rate_recipient): {'mode': 'all'}}, 'formats': ['xlsx']})
    R.check('#85 #179 Email 預覽真實執行率為 12.25%', '真實執行率' in rate_preview['messages'][0]['html'] and '12.25%' in rate_preview['messages'][0]['html'])
    _, _, rate_md = c.get('/api/export-data', project_id=rate_pid, scope='overall', format='md')
    R.check('#179 Markdown 匯出執行率兩位小數', '12.25%' in rate_md.decode('utf-8-sig'), rate_md.decode('utf-8-sig')[:400])
    _, _, rate_overall_xlsx = c.get('/api/export-data', project_id=rate_pid, scope='overall', format='xlsx')
    rate_ws = list(xlsx_sheets(rate_overall_xlsx).values())[0]
    rate_cells = [cell for row in rate_ws.iter_rows() for cell in row if isinstance(cell.value,(int,float)) and cell.value == 12.25]
    R.check('#179 Excel 執行率為數值並以兩位小數格式顯示', bool(rate_cells) and all('0.00' in cell.number_format for cell in rate_cells), [(cell.coordinate, cell.number_format) for cell in rate_cells])
    # #139: future registration dates remain pending until their local calendar day.
    today_text=TODAY.strftime('%Y/%m/%d'); tomorrow=TODAY+timedelta(days=1); tomorrow_text=tomorrow.strftime('%Y/%m/%d')
    future_pid=mkproject('P-FUTURE-REGISTER',start=(TODAY-timedelta(days=30)).strftime('%Y/%m/%d'),end=(TODAY+timedelta(days=30)).strftime('%Y/%m/%d'),total=100)
    c.act('reference_save_many',project_id=future_pid,kind='owner',values=['日期組'])
    c.act('reference_save_many',project_id=future_pid,kind='subject',values=['日期測試'])
    c.act('budget_save',data=dict(project_id=future_pid,source='補助款',owner='日期組',category='業務費',subject='日期測試',initial=100))
    today_batch=create_test_batch(future_pid,today_text,'今日登錄');future_batch=create_test_batch(future_pid,tomorrow_text,'未來登錄')
    date_expense=dict(project_id=future_pid,source='補助款',owner='日期組',category='業務費',subject='日期測試',voucher_date=today_text)
    c.act('expense_save',data={**date_expense,'batch_id':today_batch,'amount':20})
    future_expense=c.act('expense_save',data={**date_expense,'batch_id':future_batch,'amount':10})
    future_book=c.get('/api/export-data',project_id=future_pid,scope='all',owner=['日期組'],format='xlsx')[2]
    future_sheets=xlsx_sheets(future_book);future_exp_rows=list(future_sheets['核銷彙總'].iter_rows(values_only=True))
    R.check('#139 今日登錄已核銷、未來登錄待核銷', any(r[0]=='已核銷' and r[8]==20 for r in future_exp_rows) and any(r[0]=='待核銷' and r[8]==10 for r in future_exp_rows),future_exp_rows[1:])
    future_total=next(r for r in future_sheets['專案經費總表'].iter_rows(values_only=True) if r[0]=='專案合計')
    R.check('#139 預算匯出分列今日與未來登錄金額',future_total[7:9]==(20,10),future_total)
    _,_,future_project_book=c.get('/api/export-projects',status='all',format='xlsx')
    future_project_rows=list(list(xlsx_sheets(future_project_book).values())[0].iter_rows(values_only=True))
    future_project_row=next(r for r in future_project_rows if r[1]=='P-FUTURE-REGISTER')
    R.check('#139 首頁真實率排除未來登錄、預估率納入',future_project_row[6:8]==(20.0,30.0),future_project_row)
    future_unit=next(r for r in c.data()['optionRows'] if r['project_id']==future_pid and r['kind']=='owner' and r['value']=='日期組')
    future_recipient=c.act('email_recipient_save',data=dict(project_id=future_pid,role='manager',name='日期主管',email='date@example.test',unit_id=future_unit['id']))['id']
    future_mail=c.post('/api/email/preview',{'project_id':future_pid,'recipient_ids':[future_recipient],'manager_scopes':{str(future_recipient):{'mode':'all'}},'formats':['xlsx']})
    R.check('#139 Email 摘要將未來登錄列為待核銷','待核銷' in future_mail['messages'][0]['html'] and '10' in future_mail['messages'][0]['html'],future_mail['messages'][0]['html'][-400:])
    migration_app.DB_PATH=srv.db
    _,future_email_payloads,_=migration_app.build_email_payloads(future_pid,[future_recipient],{str(future_recipient):{'mode':'all'}},['xlsx'])
    future_email_sheet=next(sheet for sheet in future_email_payloads[0]['sheets'] if sheet[0]=='核銷彙總')
    R.check('#139 Email 附件將未來登錄列為待核銷',any(row[0]=='待核銷' and row[8]==10 for row in future_email_sheet[2]) and any(row[0]=='已核銷' and row[8]==20 for row in future_email_sheet[2]),future_email_sheet[2])
    # #165 step 0 (#168): bootstrap status follows backend is_pending_expense for every date combination.
    no_submit=c.act('expense_save',data={**date_expense,'batch_id':create_test_batch(future_pid,'','未填登錄'),'amount':1})
    no_voucher=c.act('expense_save',data={**date_expense,'voucher_date':'','batch_id':today_batch,'amount':1})
    voided_pending=c.act('expense_save',data={**date_expense,'batch_id':future_batch,'amount':1})
    c.act('expense_bulk_void',project_id=future_pid,ids=[voided_pending['id']],voided=True)
    status_rows={x['id']:x for x in c.data()['expenses'] if x['project_id']==future_pid}
    expected_status={future_expense['id']:'pending',no_submit['id']:'pending',no_voucher['id']:'pending',voided_pending['id']:'voided'}
    today_row=next(x for x in status_rows.values() if x['amount']==20)
    R.check('#165-0 bootstrap 狀態：今日已核銷、未來/未填登錄/未填憑證待核銷、作廢優先',today_row['status']=='confirmed' and all(status_rows[i]['status']==s for i,s in expected_status.items()) and all('status' in x for x in c.data()['expenses']),{i:status_rows[i].get('status') for i in status_rows})
    c.act('expense_bulk_void',project_id=future_pid,ids=[no_submit['id'],no_voucher['id']],voided=True)
    c.act('batch_save',data=dict(id=future_batch,project_id=future_pid,submitted_date=today_text,description='未來登錄'))
    converted_book=xlsx_sheets(c.get('/api/export-data',project_id=future_pid,scope='all',owner=['日期組'],format='xlsx')[2])
    converted_rows=list(converted_book['核銷彙總'].iter_rows(values_only=True))
    R.check('#139 登錄日期到達當日後明細轉為已核銷',sum(1 for r in converted_rows if r[0]=='已核銷' and r[8] in (10,20))==2 and not any(r[0]=='待核銷' and r[8]==10 for r in converted_rows),converted_rows[1:])
    _,_,converted_project_book=c.get('/api/export-projects',status='all',format='xlsx')
    converted_project_rows=list(list(xlsx_sheets(converted_project_book).values())[0].iter_rows(values_only=True))
    converted_project_row=next(r for r in converted_project_rows if r[1]=='P-FUTURE-REGISTER')
    R.check('#139 登錄日到達後真實率自動納入明細',converted_project_row[6:8]==(30.0,30.0),converted_project_row)
    R.expect_error('#100 專案總額小數拒絕', c.err('project_save', data=dict(name='小數總額', code='P-FRACTION', start_date='2026/01/01', end_date='2026/12/31', total_budget='100.5')), '專案經費總額須為整數元')
    R.expect_error('#100 預算小數拒絕', c.err('budget_save', data=dict(project_id=rate_pid, source='補助款', owner='比率組', category='業務費', subject='雜支', initial='100.5')), '初始預算須為整數元')
    R.expect_error('#100 核銷小數拒絕', c.err('expense_save', data=dict(project_id=rate_pid, batch_id=create_test_batch(rate_pid,'','測試批次'), source='補助款', owner='比率組', category='業務費', subject='雜支', amount='100.5')), '核銷金額須為整數元')
    R.expect_error('#100 付款分配小數拒絕', c.err('expense_save', data=dict(project_id=rate_pid, batch_id=create_test_batch(rate_pid,'','測試批次'), source='補助款', owner='比率組', category='業務費', subject='雜支', amount='100', payees=[dict(name='甲', amount='50.5'), dict(name='乙', amount='49.5')])), '付款分配金額須為整數元')
    R.expect_error('#100-2 直接匯入付款分配小數含列號與欄名', c.err('import_expenses', project_id=rate_pid, rows=[dict(source='補助款', owner='比率組', category='業務費', subject='雜支', amount='1', payees=[dict(name='甲', amount='0.5'), dict(name='乙', amount='0.5')])]), '第 1 列付款分配金額須為整數元')
    R.expect_error('#100 已流用小數拒絕', c.err('transfer_save', data=dict(project_id=rate_pid, status='executed', date='2026/03/10', source='補助款', from_owner='比率組', from_category='業務費', from_subject='雜支', to_owner='比率組', to_category='業務費', to_subject='雜支', amount='100.5')), '流用金額須為整數元')
    R.expect_error('#100 規劃流用 0 元拒絕', c.err('transfer_save', data=dict(project_id=rate_pid, status='planned', source='補助款', from_owner='比率組', from_category='業務費', from_subject='雜支', amount='0')), '大於 0')
    fraction_files = [('/api/preview','單位,經費類別,經費屬性,預算科目,初始預算\n比率組,補助款,業務費,雜支,100.5\n'),('/api/preview-expenses','登錄日期,憑證日期,經費類別,單位,經費屬性,預算科目,核銷金額\n2026/03/10,,補助款,比率組,業務費,雜支,100.5\n'),('/api/preview-transfers','流用日期,經費類別,流出單位,流出經費屬性,流出預算科目,流入單位,流入經費屬性,流入預算科目,流用金額\n2026/03/10,補助款,比率組,業務費,雜支,比率組,業務費,雜支,100.5\n')]
    for endpoint, csv_text in fraction_files:
        fraction_preview = c.post(endpoint, {'project_id': rate_pid, 'files': [{'name': 'fraction.csv', 'data': base64.b64encode(csv_text.encode()).decode()}]})
        expected_field={'/api/preview':'初始預算','/api/preview-expenses':'核銷金額','/api/preview-transfers':'流用金額'}[endpoint]
        R.check(f'#100 {endpoint} 小數預覽含檔名列號與欄名並拒絕', any('fraction.csv 第 2 列' in error and f'{expected_field}須為整數元' in error for error in fraction_preview['errors']), fraction_preview['errors'])
    c.act('expense_save', data=dict(project_id=rate_pid, batch_id=rate_batch, source='補助款', owner='比率組', category='業務費', subject='雜支', amount='0', voucher_date='2026/03/09'))
    R.check('#100 核銷 0 元可儲存', any(e['project_id'] == rate_pid and e['amount'] == 0 for e in c.data()['expenses']))
    c.act('reference_save_many', project_id=rate_pid, kind='owner', values=['A單位'])
    R.expect_error('#101 全形單位撞名拒絕', c.err('reference_save_many', project_id=rate_pid, kind='owner', values=['Ａ單位']), '已在管理清單中')
    R.check('#101 全形英數正規化', any(r['project_id'] == rate_pid and r['kind'] == 'owner' and r['value'] == 'A單位' for r in c.data()['optionRows']))
    c.act('reference_save_many', project_id=rate_pid, kind='category', values=['業務費(一)'])
    c.act('budget_save', data=dict(project_id=rate_pid, source='補助款', owner='A單位', category='業務費(一)', subject='雜支', initial=0))
    fullwidth_csv = '單位,經費類別,經費屬性,預算科目,初始預算\nＡ單位,補助款,業務費（一）,雜支,0\n'
    fullwidth_preview = c.post('/api/preview', {'project_id': rate_pid, 'files': [{'name': 'fullwidth.csv', 'data': base64.b64encode(fullwidth_csv.encode()).decode()}]})
    R.check('#101 匯入全形選項對應既有資料', not fullwidth_preview['errors'] and fullwidth_preview['rows'][0]['owner'] == 'A單位' and fullwidth_preview['rows'][0]['category'] == '業務費(一)' and not fullwidth_preview['new_options']['owner'] and not fullwidth_preview['new_options']['category'], fullwidth_preview)
    cap_pid = mkproject('P-CAP-RATE', total=1000)
    c.act('reference_save_many', project_id=cap_pid, kind='owner', values=['合計組'])
    c.act('reference_save_many', project_id=cap_pid, kind='subject', values=['雜支'])
    c.act('budget_save', data=dict(project_id=cap_pid, source='補助款', owner='合計組', category='業務費', subject='雜支', initial=750))
    c.act('expense_save', data=dict(project_id=cap_pid, batch_id=create_test_batch(cap_pid,'','測試批次'), source='補助款', owner='合計組', category='業務費', subject='雜支', amount=110))
    _, _, cap_export = c.get('/api/export-data', project_id=cap_pid, scope='overall', format='xlsx')
    cap_sheets = xlsx_sheets(cap_export)
    cap_total = next(row for row in cap_sheets['專案經費總表'].iter_rows(values_only=True) if row[0] == '專案合計')
    R.check('#200-A 專案合計執行率改以流用後預算合計為分母（110÷750）', cap_total[-1] == 14.67, cap_total)
    attr_pid = mkproject('P-FLOW-ATTR', total=200)
    c.act('reference_save_many', project_id=attr_pid, kind='owner', values=['屬性組'])
    c.act('reference_save_many', project_id=attr_pid, kind='subject', values=['雜支','印刷費'])
    for category, subject, initial in [('業務費','雜支',100),('業務費','印刷費',0),('人事費','雜支',0),('人事費','印刷費',100)]:
        c.act('budget_save', data=dict(project_id=attr_pid, source='補助款', owner='屬性組', category=category, subject=subject, initial=initial))
    for category, from_subject, to_subject, amount in [('業務費','雜支','印刷費',10),('人事費','印刷費','雜支',20)]:
        c.act('transfer_save', data=dict(project_id=attr_pid, status='executed', date='2026/03/10', source='補助款', from_owner='屬性組', from_category=category, from_subject=from_subject, to_owner='屬性組', to_category=category, to_subject=to_subject, amount=amount))
    attr_report = json.loads(c.get('/api/flow-report', project_id=attr_pid, date_from='2026/03/10', date_to='2026/03/10')[2])
    R.check('#108 同名科目依屬性分列', {(x['category'],x['change']) for x in attr_report['rows'] if x['subject'] == '雜支'} == {('業務費',-10),('人事費',20)}, attr_report['rows'])
    reserve_pid = mkproject('P-SAME-RESERVE', total=100)
    c.act('reference_save_many', project_id=reserve_pid, kind='owner', values=['甲組'])
    c.act('reference_save_many', project_id=reserve_pid, kind='subject', values=['雜支','印刷費','講師費'])
    for subject, initial in [('雜支',100),('印刷費',0),('講師費',0)]:
        c.act('budget_save', data=dict(project_id=reserve_pid, source='補助款', owner='甲組', category='業務費', subject=subject, initial=initial))
    c.act('transfer_save', data=dict(project_id=reserve_pid, status='planned', source='補助款', from_owner='甲組', from_category='業務費', from_subject='雜支', to_owner='甲組', to_category='業務費', to_subject='講師費', amount=100))
    reserve_id = max(t['id'] for t in c.data()['transfers'] if t['project_id'] == reserve_pid)
    blocked_reserve = c.err('expense_save', data=dict(project_id=reserve_pid, batch_id=create_test_batch(reserve_pid,'','測試批次'), source='補助款', owner='甲組', category='業務費', subject='印刷費', amount=1))
    R.check('#98 同單位規劃保留組合並詳列來源且不顯示編號', '規劃流出共 100 元' in blocked_reserve and '雜支 → 甲組／業務費／講師費 100 元' in blocked_reserve and f'#{reserve_id}' not in blocked_reserve and '可用 0 元' in blocked_reserve, blocked_reserve)
    c.act('transfer_bulk_delete', project_id=reserve_pid, ids=[reserve_id])
    c.act('expense_save', data=dict(project_id=reserve_pid, batch_id=create_test_batch(reserve_pid,'','測試批次'), source='補助款', owner='甲組', category='業務費', subject='印刷費', amount=1))
    R.check('#98 刪除規劃後可核銷', any(e['project_id'] == reserve_pid and e['subject'] == '印刷費' for e in c.data()['expenses']))
    # #155 regression: confirmed expense save/import must still access date.today()
    app_source=(Path(__file__).resolve().parents[2]/'src'/'app.py').read_text(encoding='utf-8')
    ast.parse(app_source)
    function_scope=next(child for child in symtable.symtable(app_source,'src/app.py','exec').get_children() if child.get_name()=='apply_action')
    R.check('#155 apply_action 未將 date 模組遮蔽', not function_scope.lookup('date').is_local())
    confirmed_pid=mkproject('P-DATE-SHADOW',total=200)
    c.act('reference_save_many',project_id=confirmed_pid,kind='owner',values=['日期組']);c.act('reference_save_many',project_id=confirmed_pid,kind='subject',values=['日期科目','緩衝科目'])
    c.act('budget_save',data=dict(project_id=confirmed_pid,source='補助款',owner='日期組',category='業務費',subject='日期科目',initial=100))
    c.act('budget_save',data=dict(project_id=confirmed_pid,source='補助款',owner='日期組',category='業務費',subject='緩衝科目',initial=100))
    c.act('transfer_save',data=dict(project_id=confirmed_pid,status='planned',source='補助款',from_owner='日期組',from_category='業務費',from_subject='日期科目',to_category='業務費',amount=60))
    confirmed_batch=create_test_batch(confirmed_pid,date.today().isoformat(),'日期遮蔽存檔')
    confirmed_data=dict(project_id=confirmed_pid,batch_id=confirmed_batch,source='補助款',owner='日期組',category='業務費',subject='日期科目',amount=30,voucher_date=date.today().isoformat())
    confirmed_expense=c.act('expense_save',data=confirmed_data)
    R.check('#155 有圈存且日期齊全的核銷可存檔',bool(confirmed_expense))
    confirmed_id=next(e['id'] for e in c.data()['expenses'] if e['project_id']==confirmed_pid and e['note']==confirmed_data.get('note',''))
    c.act('expense_save',data={**confirmed_data,'id':confirmed_id})
    R.check('#155 編輯既有核銷不重複扣除舊金額',next(e['amount'] for e in c.data()['expenses'] if e['id']==confirmed_id)==30)
    R.expect_error('#155 編輯核銷後低於科目規劃圈存（#200-G 用語：扣掉已核銷後）',c.err('expense_save',data={**confirmed_data,'id':confirmed_id,'amount':41}),'扣掉已核銷後')
    imported=c.act('import_expenses',project_id=confirmed_pid,rows=[dict(submitted_date=date.today().isoformat(),voucher_date=date.today().isoformat(),source='補助款',owner='日期組',category='業務費',subject='日期科目',amount=10,batch_description='日期遮蔽匯入')],batch_mode='merge')
    R.check('#155 兩個日期齊全的核銷可匯入',imported['count']==1,imported)
    pending_pid=mkproject('P-PENDING-ROOM',total=100)
    c.act('reference_save_many',project_id=pending_pid,kind='owner',values=['同組']);c.act('reference_save_many',project_id=pending_pid,kind='subject',values=['來源','目標'])
    for subject,initial in [('來源',100),('目標',0)]:c.act('budget_save',data=dict(project_id=pending_pid,source='補助款',owner='同組',category='業務費',subject=subject,initial=initial))
    c.act('expense_save',data=dict(project_id=pending_pid,batch_id=create_test_batch(pending_pid,'','待核銷'),source='補助款',owner='同組',category='業務費',subject='目標',amount=50))
    pending_item=item(pending_pid,'同組','來源')
    R.check('#155 待核銷仍扣可用餘額但不扣流出額度',pending_item['available_balance']==100 and pending_item['transfer_room']==100,pending_item)
    c.act('transfer_save',data=dict(project_id=pending_pid,status='executed',date='2026/06/01',source='補助款',from_owner='同組',from_category='業務費',from_subject='來源',to_owner='同組',to_category='業務費',to_subject='目標',amount=100))
    R.check('#156 同單位已流用不重複套控管組上限',item(pending_pid,'同組','來源')['budget']==0 and item(pending_pid,'同組','目標')['budget']==100)
    advice_pid=mkproject('P-CAP-ADVICE',total=300)
    c.act('reference_save_many',project_id=advice_pid,kind='owner',values=['額度組','另一組']);c.act('reference_save_many',project_id=advice_pid,kind='subject',values=['業務科目','人事科目'])
    for owner,category,subject in [('額度組','業務費','業務科目'),('額度組','人事費','人事科目'),('另一組','業務費','業務科目')]:c.act('budget_save',data=dict(project_id=advice_pid,source='補助款',owner=owner,category=category,subject=subject,initial=100))
    group_advice=c.err('expense_save',data=dict(project_id=advice_pid,batch_id=create_test_batch(advice_pid,'','控管組上限'),source='補助款',owner='額度組',category='業務費',subject='業務科目',amount=101))
    R.check('#156 控管組額度不足提供可流入的建議','同單位同屬性' in group_advice and '可先從其他單位流用進來' in group_advice and group_advice.count('請')<=1,group_advice)
    unit_advice=c.err('expense_save',data=dict(project_id=advice_pid,batch_id=create_test_batch(advice_pid,'','單位上限'),source='補助款',owner='另一組',category='業務費',subject='業務科目',amount=101))
    R.check('#156 單位額度不足提供單位層建議','單位「另一組」' in unit_advice and '調整流出單位或金額' in unit_advice,unit_advice)
    estimate_pid = mkproject('P-ESTIMATE-GROUP', total=30090)
    c.act('reference_save_many', project_id=estimate_pid, kind='owner', values=['甲組','乙組','丙組'])
    c.act('reference_save_many', project_id=estimate_pid, kind='subject', values=['講座鐘點費'])
    for owner in ['甲組','乙組','丙組']:
        c.act('budget_save', data=dict(project_id=estimate_pid, source='補助款', owner=owner, category='業務費', subject='講座鐘點費', initial=10030))
    c.act('rule_save_many', project_id=estimate_pid, rules=[dict(source='補助款', category='業務費', subject='講座鐘點費')])
    _, _, estimate_bytes = c.get('/api/estimate-export', project_id=estimate_pid)
    estimate_rows = list(xlsx_sheets(estimate_bytes)['分組總表'].iter_rows(values_only=True))
    R.check('#109 逐筆加總 636、整組直接算 635', estimate_rows[1][4:7] == (636,635,1) and estimate_rows[-1][4:7] == (636,635,1), estimate_rows)
    c.act('transfer_save', data=dict(project_id=estimate_pid, status='planned', source='補助款', from_owner='甲組', from_category='業務費', from_subject='講座鐘點費', to_category='業務費', amount=30))
    _, _, estimate_reserved_bytes = c.get('/api/estimate-export', project_id=estimate_pid)
    estimate_reserved_rows = list(xlsx_sheets(estimate_reserved_bytes)['分組總表'].iter_rows(values_only=True))
    R.check('#109 估算母數扣規劃保留', estimate_reserved_rows[1][3] == 30060, estimate_reserved_rows)
    c.act('budget_save', data=dict(project_id=estimate_pid, source='自籌款', owner='甲組', category='業務費', subject='講座鐘點費', initial=0))
    c.act('rule_save_many', project_id=estimate_pid, rules=[dict(source='自籌款', category='業務費', subject='講座鐘點費')])
    _, _, separated_bytes = c.get('/api/estimate-export', project_id=estimate_pid)
    separated_rows = list(xlsx_sheets(separated_bytes)['分組總表'].iter_rows(values_only=True))
    R.check('#109 同名科目跨經費類別分組', {(row[0],row[1]) for row in separated_rows if row[1] == '業務費'} == {('補助款','業務費'),('自籌款','業務費')}, separated_rows)
    # #183: confirmed subject overspend needs a backend-driven confirmation.
    t183=TODAY.strftime('%Y/%m/%d')
    p183=mkproject('P-183',start=(TODAY-timedelta(days=30)).strftime('%Y/%m/%d'),end=(TODAY+timedelta(days=30)).strftime('%Y/%m/%d'),total=1000)
    c.act('reference_save_many',project_id=p183,kind='owner',values=['確認組'])
    c.act('reference_save_many',project_id=p183,kind='subject',values=['甲科目','乙科目','丙科目'])
    for subj,init in (('甲科目',100),('乙科目',900)):c.act('budget_save',data=dict(project_id=p183,source='補助款',owner='確認組',category='業務費',subject=subj,initial=init))
    b183=create_test_batch(p183,t183,'183 批次')
    e183=dict(project_id=p183,source='補助款',owner='確認組',category='業務費',subject='甲科目',voucher_date=t183)
    first183=c.act('expense_save',data={**e183,'batch_id':b183,'amount':80})
    void183=c.act('expense_save',data={**e183,'batch_id':b183,'amount':10})
    c.act('expense_bulk_void',project_id=p183,ids=[void183['id']],voided=True)
    rows183=lambda:[x for x in c.data()['expenses'] if x['project_id']==p183]
    batch183=lambda:next(x for x in c.data()['batches'] if x['id']==b183)
    n183=len(rows183())
    ask=c.act('expense_save',data={**e183,'batch_id':b183,'amount':70})
    R.check('#183 已核銷超出科目可用時要求確認且不寫入',ask.get('confirmation_required') and ask.get('reason')=='subject_overspend' and ask.get('excess')==50 and ask.get('subject')=='甲科目' and ask.get('batch_item_count')==2 and ask.get('new_batch') is False and len(rows183())==n183,ask)
    budgets183=len([b for b in c.data()['budgets'] if b['project_id']==p183]);batches183=len([x for x in c.data()['batches'] if x['project_id']==p183])
    ask_new=c.act('expense_save',data={**e183,'subject':'丙科目','create_missing_budget':True,'new_batch':{'submitted_date':t183,'description':'183 新批次'},'amount':5})
    R.check('#183 新批次與新預算明細在確認前都不寫入',ask_new.get('confirmation_required') and ask_new.get('new_batch') is True and len([b for b in c.data()['budgets'] if b['project_id']==p183])==budgets183 and len([x for x in c.data()['batches'] if x['project_id']==p183])==batches183 and len(rows183())==n183,ask_new)
    kept=c.act('expense_save',data={**e183,'batch_id':b183,'amount':70},overspend_confirmed=True)
    kept_row=next(x for x in rows183() if x['id']==kept.get('id'))
    R.check('#183 仍存已核銷：寫入且維持已核銷',kept_row['status']=='confirmed' and batch183()['submitted_date']==t183.replace('/','-'),kept_row)
    ask_edit=c.act('expense_save',data={**e183,'id':first183['id'],'batch_id':b183,'amount':80})
    R.check('#183 編輯已核銷明細也走後端確認（不報錯）',ask_edit.get('confirmation_required') and ask_edit.get('excess')==50 and ask_edit.get('batch_item_count')==2,ask_edit)
    to_pending=c.act('expense_save',data={**e183,'batch_id':b183,'amount':30},clear_batch_date=True)
    pend_rows=[x for x in rows183() if x['batch_id']==b183 and not x['voided']]
    R.check('#183 改存待核銷：同一次清空批次登錄日期、保留憑證日期、整批轉待核銷',to_pending.get('id') and batch183()['submitted_date']=='' and len(pend_rows)==3 and all(x['status']=='pending' and x['voucher_date']==t183.replace('/','-') for x in pend_rows),pend_rows)
    plain=c.act('expense_save',data={**e183,'batch_id':b183,'amount':10})
    R.check('#183 待核銷超出科目可用不跳確認',plain.get('id') and not plain.get('confirmation_required'),plain)
    ask_batch=c.act('batch_save',data=dict(id=b183,project_id=p183,submitted_date=t183,description='183 批次'))
    R.check('#183 批次補登錄日期造成超支時要求確認且不寫入',ask_batch.get('confirmation_required') and ask_batch.get('reason')=='batch_subject_overspend' and ask_batch.get('overdraws')==[{'subject':'甲科目','excess':90}] and batch183()['submitted_date']=='',ask_batch)
    c.act('batch_save',data=dict(id=b183,project_id=p183,submitted_date=t183,description='183 批次'),overspend_confirmed=True)
    R.check('#183 批次確認後才儲存登錄日期',batch183()['submitted_date']==t183.replace('/','-'),batch183())
    same_date=c.act('batch_save',data=dict(id=b183,project_id=p183,submitted_date=t183,description='183 批次說明'))
    R.check('#183 已核銷批次再存不重複確認',not same_date.get('confirmation_required') and batch183()['description']=='183 批次說明',same_date)
    check_181(P)
    # #180: rule_sync saves the full checked set in one operation.
    def rule_keys(pid): return {(r['source'], r['category'], r['subject']) for r in c.data()['rules'] if r['project_id'] == pid}
    sync_result = c.act('rule_sync', project_id=estimate_pid, rules=[dict(source='自籌款', category='業務費', subject='講座鐘點費')])
    R.check('#180 rule_sync 取消勾選即刪除、保留勾選者', rule_keys(estimate_pid) == {('自籌款','業務費','講座鐘點費')} and sync_result.get('added') == 0 and sync_result.get('removed') == 1, (sync_result, rule_keys(estimate_pid)))
    sync_result = c.act('rule_sync', project_id=estimate_pid, rules=[dict(source='補助款', category='業務費', subject='講座鐘點費'), dict(source='自籌款', category='業務費', subject='講座鐘點費')])
    R.check('#180 rule_sync 新勾選即新增', rule_keys(estimate_pid) == {('補助款','業務費','講座鐘點費'),('自籌款','業務費','講座鐘點費')} and sync_result.get('added') == 1 and sync_result.get('removed') == 0, (sync_result, rule_keys(estimate_pid)))
    R.expect_error('#180 rule_sync 拒絕非本專案預算科目', c.err('rule_sync', project_id=estimate_pid, rules=[dict(source='補助款', category='業務費', subject='不存在科目')]), '不是本專案')
    R.expect_error('#180 rule_sync 拒絕重複科目', c.err('rule_sync', project_id=estimate_pid, rules=[dict(source='補助款', category='業務費', subject='講座鐘點費')]*2), '重複')
    R.check('#180 rule_sync 失敗時不改動既有設定', rule_keys(estimate_pid) == {('補助款','業務費','講座鐘點費'),('自籌款','業務費','講座鐘點費')}, rule_keys(estimate_pid))
    _, _, filtered_estimate_bytes = c.get('/api/estimate-export', project_id=estimate_pid, owner='甲組')
    filtered_estimate_rows = list(xlsx_sheets(filtered_estimate_bytes)['分組總表'].iter_rows(values_only=True))
    R.check('#109 篩選單位後合計改變', filtered_estimate_rows[-1][3:6] == (10000,211,211), filtered_estimate_rows)
    negative_pid = mkproject('P-ESTIMATE-NEGATIVE', total=100)
    c.act('reference_save_many', project_id=negative_pid, kind='owner', values=['負項組'])
    c.act('reference_save_many', project_id=negative_pid, kind='subject', values=['超支科目','正常科目'])
    for subject, initial in [('超支科目',0),('正常科目',100)]:
        c.act('budget_save', data=dict(project_id=negative_pid, source='補助款', owner='負項組', category='業務費', subject=subject, initial=initial))
    c.act('expense_save', data=dict(project_id=negative_pid, batch_id=create_test_batch(negative_pid,'','測試批次'), source='補助款', owner='負項組', category='業務費', subject='超支科目', amount=5))
    c.act('rule_save_many', project_id=negative_pid, rules=[dict(source='補助款', category='業務費', subject=subject) for subject in ('超支科目','正常科目')])
    _, _, negative_bytes = c.get('/api/estimate-export', project_id=negative_pid)
    negative_rows = list(xlsx_sheets(negative_bytes)['分組總表'].iter_rows(values_only=True))
    R.check('#109 負餘額明細母數歸零不互抵', negative_rows[1][3] == 100, negative_rows)
    R.expect_error('#104 規劃流用同一明細拒絕', c.err('transfer_save', data=dict(project_id=rate_pid, status='planned', source='補助款', from_owner='比率組', from_category='業務費', from_subject='雜支', to_owner='比率組', to_category='業務費', to_subject='雜支', amount='1')), '同一項目')
    c.act('transfer_save', data=dict(project_id=rate_pid, status='planned', source='補助款', from_owner='比率組', from_category='業務費', from_subject='雜支', to_category='業務費', amount=1))
    _, _, planned_export = c.get('/api/export-data', project_id=rate_pid, scope='all', owner='比率組', format='xlsx')
    planned_sheets = xlsx_sheets(planned_export)
    planned_rows = list(planned_sheets['流用紀錄'].iter_rows(values_only=True))
    unit_transfer_rows = list(planned_sheets['比率組_流用紀錄'].iter_rows(values_only=True))
    R.check('#107／#195 一般及單位匯出納入欄位空白的規劃流用，狀態在第一欄', planned_rows[0][0] == '狀態' and planned_rows[1][0] == '規劃中' and planned_rows[1][6] in ('', None) and unit_transfer_rows[0][0] == '狀態' and unit_transfer_rows[1][0] == '規劃中', (planned_rows, unit_transfer_rows))
    planned_total = next(row for row in planned_sheets['專案經費總表'].iter_rows(values_only=True) if row[0] == '專案合計')
    R.check('#106／#195 匯出帳面與可用餘額分列，說明改在表格下方、不再有餘額說明工作表', planned_total[9:11] == (351, 350) and '餘額說明' not in planned_sheets, planned_total)
    planned_mail = c.post('/api/email/preview', {'project_id': rate_pid, 'recipient_ids': [rate_recipient], 'manager_scopes': {str(rate_recipient): {'mode': 'all'}}, 'formats': ['xlsx']})['messages'][0]['html']
    R.check('#106 Email 帳面與可用餘額相差規劃保留', '<th>帳面餘額</th><td>351</td>' in planned_mail and '<th>可用餘額</th><td>350</td>' in planned_mail and '帳面餘額＝' in planned_mail, planned_mail[:900])
    R.check('#189 驗收：Email 摘要餘額說明改白話、一字不差，不再出現同單位同屬性', EMAIL_BALANCE_NOTE_189 in planned_mail and '同單位同屬性的科目共用額度' not in planned_mail, [s.split('</p>', 1)[0] for s in planned_mail.split('<p class="balance-note">')[1:]])
    note_rows = [r[0] for r in planned_sheets['比率組_經費'].iter_rows(values_only=True) if r and isinstance(r[0], str) and r[0].startswith('・')]
    total_note_rows = [r[0] for r in planned_sheets['專案經費總表'].iter_rows(values_only=True) if r and isinstance(r[0], str) and r[0].startswith('・')]
    R.check('#195 單位經費表下方列點：帳面餘額、可用餘額、小計列的可用餘額', note_rows == ['・帳面餘額：流用後預算扣除已核銷與待核銷後的金額。', '・可用餘額：帳面餘額再扣除規劃中的流出；已有規劃流用補足的超支不再算負數。', '・小計列的可用餘額：' + EXPORT_SHARED_NOTE_189], note_rows)
    R.check('#195 專案經費總表下方列點：帳面餘額、可用餘額', total_note_rows == ['・帳面餘額：流用後預算扣除已核銷與待核銷後的金額。', '・可用餘額：帳面餘額再扣除規劃中的流出；已有規劃流用補足的超支不再算負數。'], total_note_rows)
    bad_date_csv = '登錄日期,憑證日期,經費類別,單位,經費屬性,預算科目,核銷金額\n46100,2026/03/01,補助款,比率組,業務費,雜支,1\n'
    bad_date_preview = c.post('/api/preview-expenses', {'project_id': rate_pid, 'files': [{'name': 'serial.csv', 'data': base64.b64encode(bad_date_csv.encode()).decode()}]})
    R.check('#104 CSV 純數字日期拒絕並標列號', any('serial.csv 第 2 列' in error and '日期' in error for error in bad_date_preview['errors']), bad_date_preview['errors'])
    date_workbook = Workbook(); date_sheet = date_workbook.active
    date_sheet.append(['登錄日期','憑證日期','經費類別','單位','經費屬性','預算科目','核銷金額'])
    date_sheet.append([46100,'','補助款','比率組','業務費','雜支',1])
    date_buffer = io.BytesIO(); date_workbook.save(date_buffer)
    numeric_date_preview = c.post('/api/preview-expenses', {'project_id': rate_pid, 'files': [{'name': 'numeric-date.xlsx', 'data': base64.b64encode(date_buffer.getvalue()).decode()}]})
    R.check('#104 xlsx 數值日期仍接受', not numeric_date_preview['errors'] and numeric_date_preview['rows'][0]['submitted_date'].startswith('2026-'), numeric_date_preview)
    future_pid = mkproject('P-FUTURE-WARN', end='2099/12/31', total=100)
    c.act('reference_save_many', project_id=future_pid, kind='owner', values=['未來組'])
    c.act('reference_save_many', project_id=future_pid, kind='subject', values=['雜支'])
    c.act('budget_save', data=dict(project_id=future_pid, source='補助款', owner='未來組', category='業務費', subject='雜支', initial=100))
    tomorrow = (TODAY + timedelta(days=1)).strftime('%Y/%m/%d')
    future_csv = f'登錄日期,憑證日期,經費類別,單位,經費屬性,預算科目,核銷金額\n{tomorrow},2026/03/01,補助款,未來組,業務費,雜支,1\n'
    future_preview = c.post('/api/preview-expenses', {'project_id': future_pid, 'files': [{'name': 'future.csv', 'data': base64.b64encode(future_csv.encode()).decode()}]})
    R.check('#103 未來登錄日期只警告不阻擋', not future_preview['errors'] and any('此登錄日期晚於今天' in warning for warning in future_preview['warnings']), future_preview)
    R.check('#103 Email 範圍文案更新', '截至寄送時系統中的全部紀錄' in rate_preview['messages'][0]['html'])
    R.check('信件 HTML 含「專案預算合計」「已核銷」', '專案預算合計' in mm['html'] and '已核銷' in mm['html'], '')
    R.check('#96 Email 摘要表格只出現一次', mm['html'].count('專案預算合計') == 1)
    R.check('附件三種格式', len(um['attachment_names']) == 3, um['attachment_names'])
    sent = c.post('/api/email/send', {'project_id': P, 'recipient_ids': [r1, r2, r3], 'manager_scopes': {str(r2): {'mode': 'all'}}, 'formats': ['xlsx', 'pdf']})
    job = None
    for _ in range(100):
        job = json.loads(c.get('/api/email/progress', batch_id=sent['batch_id'])[2])
        if job['status'] != 'sending': break
        time.sleep(0.2)
    R.check('寄送完成：成功 2、失敗 1', job['status'] == 'complete' and job['sent'] == 2 and job['failed'] == 1, job)
    logs = [l for l in c.data()['email_logs'] if l['project_id'] == P]
    R.check('寄送紀錄 3 筆，失敗者有錯誤訊息', len(logs) == 3 and any(l['status'] == 'failed' and l['error'] for l in logs), [(l['recipient_email'], l['status']) for l in logs])
    import email as _email
    msgs = smtp.messages()
    R.check('假 SMTP 收到 2 封', len(msgs) == 2, msgs)
    if msgs:
        m = _email.message_from_bytes(next(p for p in msgs if 'unit1' in p.name).read_bytes())
        att = [part.get_filename() for part in m.walk() if part.get_filename()]
        R.check('信件附件 xlsx+pdf 且檔名含專案編號', sorted(a.rsplit('.', 1)[1] for a in att) == ['pdf', 'xlsx'] and all('P-MAIN' in a for a in att), att)
        R.check('寄件者顯示名稱', '經費系統' in str(_email.header.make_header(_email.header.decode_header(m['From']))), m['From'])
    c.act('email_logs_delete', project_id=P, ids=[l['id'] for l in logs])
    R.check('批次刪除寄送紀錄', not [l for l in c.data()['email_logs'] if l['project_id'] == P])
    # option rename keeps recipient unit mapping
    c.act('reference_save', data=dict(project_id=P, kind='owner', from_value='教學發展組', value='教學發展組(新)'))
    rec = next(r for r in c.data()['email_recipients'] if r['id'] == r1)
    R.check('單位更名後收件人所屬單位同步', rec['unit_name'] == '教學發展組(新)', rec)
    R.check('單位更名後預算/核銷同步', any(b['owner'] == '教學發展組(新)' for b in budgets(P)) and not any(b['owner'] == '教學發展組' for b in budgets(P)))
    oracle_check(P, 'P-MAIN 更名後')

    # ------------------------------------------------------------------
    R.sec('S9a 審查修正：編輯、重複匯入與刪除紀錄')
    PR = mkproject('P-REVIEW', total=1000)
    c.act('reference_save_many', project_id=PR, kind='owner', values=['甲組'])
    c.act('reference_save_many', project_id=PR, kind='subject', values=['印刷費', '雜支', '差旅費'])
    for subject, amount in [('印刷費', 1000), ('雜支', 0), ('差旅費', 0)]:
        c.act('budget_save', data=dict(project_id=PR, source='補助款', owner='甲組', category='業務費', subject=subject, initial=amount))
    batch = create_test_batch(PR, '2026/03/10', '審查測試')
    exp = dict(project_id=PR, batch_id=batch, voucher_date='2026/03/09', source='補助款', owner='甲組', category='業務費', subject='雜支', amount=500, note='測試支出')
    transfer = dict(project_id=PR, status='executed', date='2026/03/08', source='補助款', from_owner='甲組', from_category='業務費', from_subject='印刷費', to_owner='甲組', to_category='業務費', to_subject='雜支', amount=500, note='測試流用')
    c.act('transfer_save', data=transfer)
    tid = next(t['id'] for t in c.data()['transfers'] if t['project_id'] == PR)
    c.act('expense_save', data=exp)
    eid = next(e['id'] for e in c.data()['expenses'] if e['project_id'] == PR)
    c.act('expense_save', data={**exp, 'id': eid, 'amount': 499})
    R.check('#82 編輯既有核銷可更新金額', next(e['amount'] for e in c.data()['expenses'] if e['id'] == eid) == 499)
    c.act('expense_save', data={**exp, 'id': eid, 'amount': 500})
    preview = c.act('transfer_save', data={**transfer, 'id': tid, 'amount': 1})
    R.check('#93 編輯流用透支需確認', preview.get('confirmation_required') and preview['overdraws'][0]['deficit'] == 499, preview)
    R.check('#93 取消確認不寫入', next(t['amount'] for t in c.data()['transfers'] if t['id'] == tid) == 500)
    c.act('transfer_save', data={**transfer, 'id': tid, 'amount': 1}, confirm_overdraw=True)
    R.check('#93 確認後才儲存', next(t['amount'] for t in c.data()['transfers'] if t['id'] == tid) == 1)
    c.act('transfer_save', data={**transfer, 'id': tid, 'amount': 500}, confirm_overdraw=True)
    planned_preview = c.act('transfer_save', data={**transfer, 'id': tid, 'status': 'planned'})
    R.check('#93 已流用改回規劃中也需確認', planned_preview.get('confirmation_required') and planned_preview['overdraws'][0]['deficit'] == 500, planned_preview)
    target_preview = c.act('transfer_save', data={**transfer, 'id': tid, 'to_subject': '差旅費'})
    R.check('#93 改流入科目也需確認', target_preview.get('confirmation_required') and any(x['subject'] == '雜支' and x['deficit'] == 500 for x in target_preview['overdraws']), target_preview)
    import_row = dict(source='補助款', owner='甲組', category='業務費', subject='雜支', amount=500, submitted_date='2026/03/10', voucher_date='2026/03/09', note='測試支出', payees=[])
    R.expect_error('#94 後端拒絕未確認的重複核銷', c.err('import_expenses', project_id=PR, rows=[import_row]), '可能與既有')
    csv_exp = '登錄日期,憑證日期,經費類別,單位,經費屬性,預算科目,核銷金額,備註\n2026/03/10,2026/03/09,補助款,甲組,業務費,雜支,500,測試支出\n'
    pv_exp = c.post('/api/preview-expenses', {'project_id': PR, 'files': [{'name': 'duplicate.csv', 'data': base64.b64encode(csv_exp.encode()).decode()}]})
    R.check('#94 核銷預覽標示既有 ID', bool(pv_exp['duplicates']) and pv_exp['duplicates'][0]['matches'][0]['id'] == eid, pv_exp.get('duplicates'))
    R.expect_error('#94 後端拒絕未確認的重複流用', c.err('import_transfers', project_id=PR, rows=[transfer]), '可能與既有')
    csv_transfer = '流用日期,經費類別,流出單位,流出經費屬性,流出預算科目,流入單位,流入經費屬性,流入預算科目,流用金額,備註\n2026/03/08,補助款,甲組,業務費,印刷費,甲組,業務費,雜支,500,測試流用\n'
    pv_transfer = c.post('/api/preview-transfers', {'project_id': PR, 'files': [{'name': 'duplicate_transfer.csv', 'data': base64.b64encode(csv_transfer.encode()).decode()}]})
    R.check('#94 流用預覽標示既有 ID', bool(pv_transfer['duplicates']) and pv_transfer['duplicates'][0]['matches'][0]['id'] == tid, pv_transfer.get('duplicates'))
    accepted_exp = c.act('import_expenses', project_id=PR, rows=[import_row], confirm_duplicates=True)
    R.check('#94 明確確認後仍可匯入同內容核銷', accepted_exp['count'] == 1 and len([e for e in c.data()['expenses'] if e['project_id'] == PR]) == 2)
    accepted_transfer = c.act('import_transfers', project_id=PR, rows=[transfer], confirm_duplicates=True)
    R.check('#94 明確確認後仍可匯入同內容流用', accepted_transfer['count'] == 1 and len([t for t in c.data()['transfers'] if t['project_id'] == PR]) == 2)
    c.act('expense_bulk_delete', project_id=PR, ids=[eid])
    logs = c.act('expense_delete_log', project_id=PR)['rows']
    R.check('#95 刪除快照保留原內容', len(logs) == 1 and logs[0]['original_expense_id'] == eid and logs[0]['amount'] == 500 and logs[0]['batch_id'] == batch and logs[0]['note'] == '測試支出', logs)
    R.check('#95 刪除紀錄不影響核銷統計', sum(e['amount'] for e in c.data()['expenses'] if e['project_id'] == PR and not e['voided']) == 500)
    PA = mkproject('P-AUDIT', total=1000)
    c.act('reference_save_many', project_id=PA, kind='owner', values=['甲組'])
    c.act('reference_save_many', project_id=PA, kind='subject', values=['雜支'])
    c.act('budget_save', data=dict(project_id=PA, source='補助款', owner='甲組', category='業務費', subject='雜支', initial=1000))
    dated_batch = create_test_batch(PA, '2026/03/01', '紙本批次')
    pending_batch = create_test_batch(PA, '', '待核銷批次')
    audit_base = dict(project_id=PA, source='補助款', owner='甲組', category='業務費', subject='雜支')
    c.act('expense_save', data={**audit_base, 'batch_id':dated_batch, 'amount':100, 'payees':[{'name':'廠商甲','amount':100}]})
    c.act('expense_save', data={**audit_base, 'batch_id':pending_batch, 'amount':50})
    c.act('expense_save', data={**audit_base, 'batch_id':dated_batch, 'amount':20})
    audit_ids = [e['id'] for e in c.data()['expenses'] if e['project_id'] == PA]
    c.act('expense_bulk_void', project_id=PA, ids=[max(audit_ids)], voided=True)
    R.expect_error('#95 刪除失敗整批回滾', c.err('expense_bulk_delete', project_id=PA, ids=audit_ids+[99999999]), '不存在')
    R.check('#95 刪除失敗不留快照', not c.act('expense_delete_log', project_id=PA)['rows'] and len([e for e in c.data()['expenses'] if e['project_id'] == PA]) == 3)
    c.act('expense_bulk_delete', project_id=PA, ids=audit_ids)
    audit_logs = c.act('expense_delete_log', project_id=PA)['rows']
    R.check('#95 三種狀態刪除皆留快照與付款分配', len(audit_logs) == 3 and sorted(x['amount'] for x in audit_logs) == [20,50,100] and sum(bool(x['voided']) for x in audit_logs) == 1 and any(x['payees'] == [{'name':'廠商甲','amount':100.0}] for x in audit_logs), audit_logs)
    PD = mkproject('P-RESTORE-DATE', start='2026/01/01', end='2026/12/31', total=100)
    c.act('reference_save_many', project_id=PD, kind='owner', values=['甲組'])
    c.act('reference_save_many', project_id=PD, kind='subject', values=['雜支'])
    c.act('budget_save', data=dict(project_id=PD, source='補助款', owner='甲組', category='業務費', subject='雜支', initial=100))
    bd = create_test_batch(PD, '2026/01/15', '日期')
    c.act('expense_save', data=dict(project_id=PD, batch_id=bd, source='補助款', owner='甲組', category='業務費', subject='雜支', amount=10))
    ed = next(e['id'] for e in c.data()['expenses'] if e['project_id'] == PD)
    c.act('expense_bulk_void', project_id=PD, ids=[ed], voided=True)
    c.act('project_save', data=dict(id=PD, name='日期', code='P-RESTORE-DATE', start_date='2026/02/01', end_date='2026/12/31', total_budget=100))
    R.expect_error('#83 期間外核銷不可復原', c.err('expense_bulk_void', project_id=PD, ids=[ed], voided=False), '登錄日期')
    R.check('#83 復原失敗仍維持作廢', next(e['voided'] for e in c.data()['expenses'] if e['id'] == ed) == 1)
    R.expect_error('#85 倍率超過兩位小數被拒', c.err('default_rate_save', rate_percent='2.115'), '小數點後 2 位')
    PN = mkproject('P-NORMALIZE', total=100)
    c.act('reference_save_many', project_id=PN, kind='owner', values=['甲單位'])
    c.act('reference_save_many', project_id=PN, kind='subject', values=['雜支'])
    dirty_csv = '單位,經費類別,經費屬性,預算科目,初始預算\n\u00a0甲單位\u200b,補助款,業務費,雜支,100\n'
    pv_norm = c.post('/api/preview', {'project_id': PN, 'files': [{'name': 'normalize.csv', 'data': base64.b64encode(dirty_csv.encode()).decode()}]})
    R.check('#84 預覽清理 NBSP 與零寬字元', not pv_norm['errors'] and pv_norm['rows'][0]['owner'] == '甲單位' and not pv_norm['new_options']['owner'], pv_norm)
    c.act('import_budget', project_id=PN, rows=pv_norm['rows'])
    R.check('#84 匯入對應既有單位', len(budgets(PN)) == 1 and budgets(PN)[0]['owner'] == '甲單位')
    csv_lines = '登錄日期,憑證日期,經費類別,單位,經費屬性,預算科目,核銷金額,備註\n2026/03/10,2026/03/09,補助款,甲單位,業務費,雜支,1,"跨\n行"\n2026/03/10,2026/03/09,補助款,甲單位,業務費,雜支,錯誤,\n'
    pv_lines = c.post('/api/preview-expenses', {'project_id': PN, 'files': [{'name': 'lines.csv', 'data': base64.b64encode(csv_lines.encode()).decode()}]})
    R.check('#89 CSV 多行欄位後的實體列號', any('第 4 列' in error for error in pv_lines['errors']), pv_lines['errors'])
    ns = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
    header = ['單位', '經費類別', '經費屬性', '預算科目', '初始預算']
    cells = ''.join(f'<c r="{chr(65+i)}1" t="inlineStr"><is><t>{name}</t></is></c>' for i, name in enumerate(header))
    values = [('A', '<c r="A6" t="s"><v>0</v></c>'), ('B', '<c r="B6" t="inlineStr"><is><t>補助款</t></is></c>'), ('C', '<c r="C6" t="inlineStr"><is><t>業務費</t></is></c>'), ('D', '<c r="D6" t="inlineStr"><is><t>雜支</t></is></c>'), ('E', '<c r="E6" t="b"><v>1</v></c>')]
    data_cells = ''.join(cell for _, cell in values)
    sheet_xml = f'<worksheet xmlns="{ns}"><sheetData><row r="1">{cells}</row><row r="6">{data_cells}</row></sheetData></worksheet>'
    wb_xml = f'<workbook xmlns="{ns}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>'
    rel_xml = '<Relationships><Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>'
    strings_xml = f'<sst xmlns="{ns}"><si><r><t>甲單位</t></r><rPh><t>こう</t></rPh></si></sst>'
    xbuf = io.BytesIO()
    with zipfile.ZipFile(xbuf, 'w') as archive:
        for path, body in [('xl/workbook.xml',wb_xml), ('xl/_rels/workbook.xml.rels',rel_xml), ('xl/worksheets/sheet1.xml',sheet_xml), ('xl/sharedStrings.xml',strings_xml)]:
            archive.writestr(path, body)
    pv_xlsx = c.post('/api/preview', {'project_id': PN, 'files': [{'name': 'typed.xlsx', 'data': base64.b64encode(xbuf.getvalue()).decode()}]})
    R.check('#89 xlsx 以列參照報錯且布林金額被拒', any('第 6 列' in error and '數字' in error for error in pv_xlsx['errors']), pv_xlsx['errors'])
    R.check('#89 sharedStrings 拼音不併入選項', pv_xlsx['rows'][0]['owner'] == '甲單位', pv_xlsx['rows'][0]['owner'])
    PC = mkproject('P-CAP-PREVIEW', total=1000)
    c.act('reference_save_many', project_id=PC, kind='owner', values=['甲組'])
    c.act('reference_save_many', project_id=PC, kind='subject', values=['印刷費', '雜支'])
    for subject in ['印刷費', '雜支']:
        c.act('budget_save', data=dict(project_id=PC, source='補助款', owner='甲組', category='業務費', subject=subject, initial=500))
    c.act('expense_save', data=dict(project_id=PC, batch_id=create_test_batch(PC,'','測試批次'), source='補助款', owner='甲組', category='業務費', subject='雜支', amount=600))
    unused = item(PC, '甲組', '印刷費')['id']
    impact = c.act('deletion_impact', project_id=PC, entity='budget', ids=[unused])
    R.check('#87 刪除預覽與組合額度驗證一致', not impact['deletable'] and bool(impact['cap_blockers']), impact)
    PI = mkproject('P-IMPROVE', total=1100)
    c.act('reference_save_many', project_id=PI, kind='owner', values=['甲組'])
    c.act('reference_save_many', project_id=PI, kind='subject', values=['印刷費', '雜支', '差旅費'])
    for subject, amount in [('印刷費', 100), ('雜支', 0), ('差旅費', 1000)]:
        c.act('budget_save', data=dict(project_id=PI, source='補助款', owner='甲組', category='業務費', subject=subject, initial=amount))
    c.act('transfer_save', data=dict(project_id=PI, status='executed', date='2026/03/01', source='補助款', from_owner='甲組', from_category='業務費', from_subject='印刷費', to_owner='甲組', to_category='業務費', to_subject='雜支', amount=50))
    ti = next(t['id'] for t in c.data()['transfers'] if t['project_id'] == PI)
    c.act('expense_save', data=dict(project_id=PI, batch_id=create_test_batch(PI,'','測試批次'), source='補助款', owner='甲組', category='業務費', subject='印刷費', amount=120))
    removed = c.act('transfer_bulk_delete', project_id=PI, ids=[ti])
    R.check('#88 刪除流用使負餘額改善時不警告', removed['count'] == 1 and not removed.get('confirmation_required'), removed)
    c.act('project_delete', id=PR)
    st, _, raw_backup = c.get('/api/backup'); audit_db = RUN / 'audit_cascade.db'; audit_db.write_bytes(raw_backup)
    with sqlite3.connect(audit_db) as audit:
        R.check('#95 刪除專案一併移除刪除紀錄', audit.execute('SELECT COUNT(*) FROM expense_delete_log WHERE project_id=?', (PR,)).fetchone()[0] == 0)

    R.sec('S9b 金額審查修正（#200）')
    tom200 = (date.today() + timedelta(days=1)).isoformat(); yest200 = (date.today() - timedelta(days=1)).isoformat()
    def setup200(code):
        c.act('project_save', data=dict(name='審查' + code, code=code, start_date='2026/01/01', end_date='2027/12/31', total_budget=10000, unit='u', contact='c', phone='1', email='a@b.test'))
        p = c.project(code)['id']
        c.act('reference_save_many', project_id=p, kind='owner', values=['甲', '乙'])
        c.act('reference_save_many', project_id=p, kind='subject', values=['A', 'B', 'C'])
        for o, s_, amt in [('甲', 'A', 1000), ('甲', 'B', 1000), ('乙', 'C', 1000)]:
            c.act('budget_save', data=dict(project_id=p, source='補助款', owner=o, subject=s_, category='業務費', initial=amt))
        return p
    def tr200(p, **kw): return dict(project_id=p, date='2026/04/01', source='補助款', from_category='業務費', to_category='業務費', **kw)
    def it200(p, o, s_): return next(x for x in c.data()['budgets'] if x['project_id'] == p and x['owner'] == o and x['subject'] == s_)
    def exp200(p, amount, submitted='', voucher='', o='甲', s_='A'):
        return dict(project_id=p, new_batch=dict(submitted_date=submitted, description='審查'), source='補助款', owner=o, subject=s_, category='業務費', amount=amount, voucher_date=voucher)
    # ① 報表單位可用餘額＝各科目可用加總（同單位規劃流出也要扣）
    p1 = setup200('P-200A')
    c.act('transfer_save', data=tr200(p1, status='planned', from_owner='甲', from_subject='A', to_owner='甲', to_subject='B', amount=300))
    screen_jia = sum(x['available_balance'] for x in c.data()['budgets'] if x['project_id'] == p1 and x['owner'] == '甲')
    book200 = xlsx_sheets(c.get('/api/export-data', project_id=p1, scope='all', owner=['甲'], format='xlsx')[2])
    rows200 = [list(r) for r in book200['甲_經費'].iter_rows(values_only=True)]
    h200 = rows200[0]; unit_total = next(r for r in rows200 if '單位合計' in r)
    R.check('#200① 匯出單位合計可用餘額＝畫面（各科目可用加總 1,700）', screen_jia == 1700 and unit_total[h200.index('可用餘額')] == 1700, (screen_jia, unit_total))
    _, _, db200 = c.get('/api/backup'); tmp200 = RUN / 'review200.db'; tmp200.write_bytes(db200)
    code200 = ("import sys,json\nsys.path.insert(0,r'%s')\nimport app\nfrom pathlib import Path\napp.DB_PATH=Path(r'%s')\nr=app.email_report_data(%d)\n"
               "print(json.dumps({'project':r['available'],'units':{u['name']:u['available'] for u in r['units']}},ensure_ascii=False))") % (str(ROOT / 'src'), str(tmp200), p1)
    import subprocess
    out200 = subprocess.run([sys.executable, '-c', code200], capture_output=True, text=True, encoding='utf-8', cwd=str(ROOT))
    em200 = json.loads(out200.stdout.strip().splitlines()[-1]) if out200.stdout.strip() else {}
    R.check('#200① Email 單位與專案可用餘額＝畫面（甲 1,700、專案 2,700）', em200.get('units', {}).get('甲') == 1700 and em200.get('project') == 2700, (em200, out200.stderr[-300:]))
    # ② 未來登錄日期的核銷不可吃掉規劃流出保留的錢
    p2 = setup200('P-200B')
    c.act('transfer_save', data=tr200(p2, status='planned', from_owner='甲', from_subject='A', to_owner='乙', to_subject='C', amount=600))
    R.expect_error('#200② 今天登錄 500 元仍被擋（保留 600）', c.err('expense_save', data=exp200(p2, 500, yest200, yest200), overspend_confirmed=True), '規劃流出')
    R.expect_error('#200② 未來登錄日期 500 元也被擋', c.err('expense_save', data=exp200(p2, 500, tom200, yest200), overspend_confirmed=True), '規劃流出')
    R.check('#200② 未來登錄日期 400 元可存（到期後仍保留 600）', 'batch_id' in c.act('expense_save', data=exp200(p2, 400, tom200, yest200), overspend_confirmed=True))
    R.expect_error('#200② 再一筆未來 100 元超過保留額被擋', c.err('expense_save', data=exp200(p2, 100, tom200, yest200), overspend_confirmed=True), '規劃流出')
    # ③ 規劃轉已流用：表單與批次轉換同一規則
    p3 = setup200('P-200C')
    c.act('transfer_save', data=tr200(p3, status='planned', from_owner='甲', from_subject='A', to_owner='乙', to_subject='C', amount=600))
    c.act('expense_save', data=exp200(p3, 800))
    tid3 = next(x['id'] for x in c.data()['transfers'] if x['project_id'] == p3)
    r3 = c.act('transfer_save', data=tr200(p3, id=tid3, status='executed', from_owner='甲', from_subject='A', to_owner='乙', to_subject='C', amount=600))
    R.check('#200③ 表單改已流用：可用不足時先要求確認（不再直接拒絕）', r3.get('confirmation_required') and r3.get('reason') == 'available_shortfall' and r3['shortfalls'][0]['amount'] == 400 and next(x for x in c.data()['transfers'] if x['id'] == tid3)['status'] == 'planned', r3)
    r3b = c.act('transfer_save', data=tr200(p3, id=tid3, status='executed', from_owner='甲', from_subject='A', to_owner='乙', to_subject='C', amount=600), confirm_shortfall=True)
    R.check('#200③ 確認後執行成功，與批次轉換結果相同', r3b.get('ok') and not r3b.get('confirmation_required') and next(x for x in c.data()['transfers'] if x['id'] == tid3)['status'] == 'executed', r3b)
    R.expect_error('#200③ 扣掉已核銷後不夠仍硬性拒絕', c.err('transfer_save', data=tr200(p3, status='executed', from_owner='甲', from_subject='B', to_owner='乙', to_subject='C', amount=1001), confirm_shortfall=True), '不能流出')
    # ④ 復原作廢的待核銷不再被誤擋
    p4 = setup200('P-200D')
    c.act('transfer_save', data=tr200(p4, status='planned', from_owner='甲', from_subject='A', to_owner='乙', to_subject='C', amount=600))
    eid4 = c.act('expense_save', data=exp200(p4, 500))['id']
    c.act('expense_bulk_void', project_id=p4, ids=[eid4], voided=True)
    R.check('#200④ 待核銷作廢後可復原', c.err('expense_bulk_void', project_id=p4, ids=[eid4], voided=False) is None and not next(x for x in c.data()['expenses'] if x['id'] == eid4)['voided'])
    # A、B、F、H：匯出執行率分母、預算 0 標超支、欄名、Markdown 千分位
    c.act('project_save', data=dict(name='審查P-200E', code='P-200E', start_date='2026/01/01', end_date='2027/12/31', total_budget=10000, unit='u', contact='c', phone='1', email='a@b.test'))
    p5 = c.project('P-200E')['id']
    c.act('reference_save_many', project_id=p5, kind='owner', values=['甲'])
    c.act('reference_save_many', project_id=p5, kind='subject', values=['A', 'B'])
    c.act('budget_save', data=dict(project_id=p5, source='補助款', owner='甲', subject='A', category='業務費', initial=1000))
    c.act('budget_save', data=dict(project_id=p5, source='補助款', owner='甲', subject='B', category='業務費', initial=0))
    c.act('expense_save', data=exp200(p5, 100, yest200, yest200, s_='B'), overspend_confirmed=True)
    rows5 = [list(r) for r in xlsx_sheets(c.get('/api/export-data', project_id=p5, scope='overall', format='xlsx')[2])['專案經費總表'].iter_rows(values_only=True)]
    h5 = rows5[0]; rate5 = h5.index('預估執行率（%）') if '預估執行率（%）' in h5 else -1
    row_b5 = next((r for r in rows5 if r[2] == 'B'), None); total5 = next((r for r in rows5 if r[0] == '專案合計'), None)
    R.check('#200-F 一般匯出欄名為「預估執行率（%）」', rate5 >= 0 and not any('含待核銷' in str(x) for x in h5), h5)
    R.check('#200-B 預算 0 有支出的科目執行率標「超支」', row_b5 is not None and row_b5[rate5] == '超支', row_b5)
    R.check('#200-A 專案合計執行率除以流用後預算合計（100÷1,000＝10.00，不是 ÷10,000）', total5 is not None and total5[rate5] == 10.0, total5)
    md5 = c.get('/api/export-data', project_id=p5, scope='overall', format='md')[2].decode('utf-8-sig')
    R.check('#200-H Markdown 匯出金額加千分位', '| 1,000 |' in md5, md5[:400])
    rec5 = c.get('/api/export-data', project_id=p5, scope='overall', format='md', report_type='reconciliation')[2].decode('utf-8-sig')
    R.check('#200-F 對帳匯出欄名為「真實執行率（%）」', '真實執行率（%）' in rec5, rec5[:300])
    for code in ('P-200A', 'P-200B', 'P-200C', 'P-200D', 'P-200E'): c.act('project_delete', id=c.project(code)['id'])

    R.sec('S10 專案刪除不留孤兒資料')
    pid = c.project('P-TR')['id']
    c.act('email_recipient_save', data=dict(project_id=pid, role='unit', name='x', email='x@example.test', unit_id=next(r['id'] for r in c.data()['optionRows'] if r['project_id'] == pid and r['kind'] == 'owner')))
    c.act('project_delete', id=pid)
    st, h, b = c.get('/api/backup'); tmp = RUN / 'api_backup_check.db'; tmp.write_bytes(b)
    con = sqlite3.connect(tmp)
    leftovers = {}
    for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'"):
        cols = [r[1] for r in con.execute(f'PRAGMA table_info("{t}")')]
        if 'project_id' in cols:
            n = con.execute(f'SELECT COUNT(*) FROM "{t}" WHERE project_id=?', (pid,)).fetchone()[0]
            if n: leftovers[t] = n
    n_pay = con.execute('SELECT COUNT(*) FROM payees WHERE expense_id NOT IN (SELECT id FROM expenses)').fetchone()[0]
    con.close()
    R.check('刪除專案後各表無殘留該專案資料', not leftovers, leftovers)
    R.check('無孤兒付款對象', n_pay == 0, n_pay)

    # ------------------------------------------------------------------
    R.sec('S11 備份與還原')
    st, h, backup = c.get('/api/backup')
    R.check('下載備份為 SQLite', backup[:15] == b'SQLite format 3', backup[:16])
    n_before = len(c.data()['projects'])
    mkproject('AFTER-BACKUP')
    try: c.post('/api/restore', {'data': base64.b64encode(b'not a db').decode()}); R.check('損壞備份應被拒', False)
    except ApiError as e: R.check('損壞備份被拒且資料不變', '備份檔' in e.body and len(c.data()['projects']) == n_before + 1, e.body)
    R.check('#102-1 測試備份包含合法單一科目超支', any(b['balance'] < 0 for b in c.data()['budgets'] if b['project_id'] == negative_pid), [b for b in c.data()['budgets'] if b['project_id'] == negative_pid])
    restore_payload = {'data': base64.b64encode(backup).decode()}
    restore_result = c.post('/api/restore', restore_payload)
    R.check('#102-1 含合法科目超支的正常備份直接還原', restore_result.get('ok') and not restore_result.get('confirmation_required'), restore_result)
    codes = [p['code'] for p in c.data()['projects']]
    R.check('還原後回到備份時狀態', len(codes) == n_before and 'AFTER-BACKUP' not in codes, codes)
    R.check('還原前保留 before-restore 檔', (RUN / '經費管理.before-restore.db').exists(), list(RUN.glob('*.db')))
    oracle_check(c.project('P-MAIN')['id'], '還原後')

    # ------------------------------------------------------------------
    R.sec('S12 其他設定')
    R.expect_error('補充保費倍率超過 100', c.err('default_rate_save', rate_percent='101'), '0 至 100')
    c.act('default_rate_save', rate_percent='3.5'); R.check('補充保費倍率可調整', c.data()['settings']['default_estimate_rate'] == 3.5)
    R.expect_error('主題背景非 JPEG 被拒', c.err('theme_background_save', data='data:image/png;base64,AAA'), 'JPEG')
    R.expect_error('#201 自訂顏色已移除：主題只接受淺色／深色', c.err('theme_choice_save', theme='custom'), '不支援的主題')
    st, _, restore_source = c.get('/api/backup')
    _notes_db = RUN / 'no-notes-check.db'; _notes_db.write_bytes(restore_source)
    with sqlite3.connect(_notes_db) as _ndb:
        _has_notes = _ndb.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='project_notes'").fetchone()
    R.check('#199 筆記區已移除：資料庫沒有筆記資料表、資料不含筆記、舊操作被拒', not _has_notes and 'project_notes' not in c.data() and c.err('project_note_save', project_id=c.project('P-MAIN')['id'], content='x') is not None)
    reserved_backup = RUN / 'over-reserved-restore.db'; reserved_backup.write_bytes(restore_source)
    with sqlite3.connect(reserved_backup) as audit:
        planned_id = audit.execute("SELECT id FROM transfers WHERE status='planned' AND from_budget_item_id IS NOT NULL LIMIT 1").fetchone()[0]
        audit.execute('UPDATE transfers SET amount=9000000 WHERE id=?', (planned_id,))
    reserved_preview = c.post('/api/restore', {'data': base64.b64encode(reserved_backup.read_bytes()).decode()})
    R.check('#102-2 圈存大於明細餘額的人造備份列出規劃圈存問題', reserved_preview.get('confirmation_required') and any(x['level'] == '規劃流出' for x in reserved_preview.get('issues', [])), reserved_preview)
    bad_backup = RUN / 'over-cap-restore.db'; bad_backup.write_bytes(restore_source)
    main_id = c.project('P-MAIN')['id']
    with sqlite3.connect(bad_backup) as audit:
        expense_id = audit.execute('SELECT id FROM expenses WHERE project_id=? LIMIT 1', (main_id,)).fetchone()[0]
        audit.execute('UPDATE expenses SET amount=9000000 WHERE id=?', (expense_id,))
    previous_amount = next(x['amount'] for x in c.data()['expenses'] if x['id'] == expense_id)
    bad_restore_payload = {'data': base64.b64encode(bad_backup.read_bytes()).decode()}
    preview_restore = c.post('/api/restore', bad_restore_payload)
    R.check('#102 超額備份先列問題且不取代', preview_restore.get('confirmation_required') and any(x['level'] == '專案核銷' for x in preview_restore.get('issues', [])) and next(x['amount'] for x in c.data()['expenses'] if x['id'] == expense_id) == previous_amount, preview_restore)
    c.post('/api/restore', {**bad_restore_payload, 'confirm_ledger_issues': True})
    R.check('#102 明確確認後才還原', next(x['amount'] for x in c.data()['expenses'] if x['id'] == expense_id) == 9000000)

    check_182(c.project('P-MAIN')['id'])
    check_164(c.project('P-MAIN')['id'])
    check_163(c.project('P-MAIN')['id'])
    check_184()
    check_205()
    check_186_187()
    check_191()
    check_192()
    check_193()
    check_195()
    check_196()
    check_169()

finally:
    srv.stop(); smtp.stop()
    real_hash_after = database_sha256()
    hash_ok = real_hash_before == real_hash_after
    if real_hash_before is None:
        print('正式資料庫不存在，略過 SHA-256 比對；測試後仍不存在:', real_hash_after is None)
        hash_ok = real_hash_after is None
    else:
        print('正式資料庫 SHA-256 前後一致:', hash_ok)
    if not hash_ok:
        print('FAIL 正式資料庫 SHA-256 前後不一致', flush=True)
        R.rows.append({'section': '隔離與安全', 'name': '正式資料庫 SHA-256 前後一致', 'ok': False, 'detail': f'before={real_hash_before!r}, after={real_hash_after!r}'})
    fails = R.summary()
    R.dump(RUN / 'api_results.json')
if fails:
    print('API 失敗項目：' + ', '.join(row['name'] for row in fails), flush=True)
    sys.exit(1)
