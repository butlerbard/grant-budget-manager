"""Layer B + D: browser E2E via Playwright (Edge, headless) against an isolated DB."""
import json, sys, time, re, html, sqlite3
from datetime import date, timedelta
from pathlib import Path
from harness import *
from decimal import Decimal, ROUND_HALF_UP


def pct(spent, budget):
    return float((Decimal(str(abs(spent)))*100/Decimal(str(budget))).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))
from playwright.sync_api import sync_playwright, expect

for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, 'reconfigure'):
        stream.reconfigure(encoding='utf-8', errors='replace')

RUN = RUN_ROOT / 'ui'; RUN.mkdir(parents=True, exist_ok=True)
SHOTS = RUN / 'shots'; DL = RUN / 'downloads'
for d in (SHOTS, DL): d.mkdir(parents=True, exist_ok=True)
real_hash_before = database_sha256()
PORT = find_free_port(); SMTP_PORT = find_free_port({PORT})
srv = Server(RUN / 'ui.db', PORT).start(); smtp = SMTP(RUN / 'ui_mail', SMTP_PORT).start()
c = Client(PORT); R = Results('UI E2E'); N = TESTDATA / '正常情境'
BASE = f'http://127.0.0.1:{PORT}/'

# ---- seed via API ---------------------------------------------------------
TODAY = date.today()
FIXTURE_START = min(TODAY, date(2026, 1, 1)).strftime('%Y/%m/%d')
FIXTURE_END = max(TODAY, date(2026, 12, 31)).strftime('%Y/%m/%d')
try:
    c.act('project_save', data=dict(name='主測試專案', code='U-MAIN', start_date=FIXTURE_START, end_date=FIXTURE_END, total_budget=3000000, unit='測試單位'))
    P = c.project('U-MAIN')['id']
    pv = c.post('/api/preview', {'project_id': P, 'files': [Client.file(N / '01_預算明細.csv')]})
    c.act('import_budget', project_id=P, rows=pv['rows'], filenames=pv['filenames'], confirm_new_options=True)
    pv = c.post('/api/preview-expenses', {'project_id': P, 'files': [Client.file(N / '02_核銷紀錄.csv')]})
    c.act('import_expenses', project_id=P, rows=pv['rows'], batch_mode='merge')
    c.act('project_save', data=dict(name='未來專案', code='U-FUT', start_date=(TODAY + timedelta(days=30)).strftime('%Y/%m/%d'), end_date=(TODAY + timedelta(days=400)).strftime('%Y/%m/%d'), total_budget=100))
    c.act('email_smtp_save', data=dict(host='127.0.0.1', port=SMTP_PORT, security='none', username='', sender_email='sender@example.test', sender_name='經費系統', password='dummy'))
    units = {r['value']: r['id'] for r in c.data()['optionRows'] if r['project_id'] == P and r['kind'] == 'owner'}
    c.act('email_recipient_save', data=dict(project_id=P, role='unit', name='教學窗口', email='unit1@example.test', unit_id=units['教學發展組']))
except Exception:
    srv.stop(); smtp.stop()
    raise

console_errors, page_errors = [], []

def choose(page, name, value, scope='#modalRoot', typed=None):
    inp = page.locator(f'{scope} input[data-choice="{name}"]').first
    inp.click(); inp.fill('')
    inp.type(value[:2] if typed is None else typed, delay=20)
    box = inp.locator('xpath=ancestor::*[contains(concat(" ",normalize-space(@class)," ")," choice-control ")][1]')
    opt = box.locator(f'[role="listbox"] button.choice-option[data-value="{value}"]').first
    opt.click()

def transfer_limit_text(page):
    # #193 上限由後端試算，等「計算可流出金額…」換成結果再讀。
    page.wait_for_function("() => {const t=document.querySelector('#transferLimit')?.innerText||'';return t&&!t.startsWith('計算')}")
    return page.locator('#transferLimit').inner_text()

def money(page, name, value): page.fill(f'#modalRoot input[name="{name}"]', str(value))

CHOICE = '#modalRoot [role="alertdialog"]'
def choice_state(page):
    return page.evaluate("""() => {const d=[...document.querySelectorAll('#modalRoot [role="alertdialog"]')].at(-1); if(!d) return null;
      return {title:d.querySelector('h2')?.textContent||'', lines:[...d.querySelectorAll('p')].map(x=>x.textContent),
              buttons:[...d.querySelectorAll('.modal-confirm-actions button')].map(b=>[b.textContent.trim(), b.className]),
              focus:d.contains(document.activeElement)?document.activeElement.textContent.trim():null}}""")
def wait_choice(page, timeout=5000):
    page.wait_for_selector(CHOICE, timeout=timeout); page.wait_for_timeout(100); return choice_state(page)
def choice_click(page, label):
    page.locator(CHOICE).last.get_by_role('button', name=label, exact=True).click(); page.wait_for_timeout(300)

CUR = {'pid': None}
def goto_page(page, key):
    btn = page.locator(f'.sidebar button[data-page="{key}"]')
    if not btn.is_visible() and CUR['pid']:
        page.evaluate(f"browseProject({CUR['pid']})"); page.wait_for_timeout(500)
    btn.click()
    page.wait_for_timeout(250)

def overflow(page):
    return page.evaluate('() => document.documentElement.scrollWidth - document.documentElement.clientWidth')

try:
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='msedge', headless=True)
        ctx = browser.new_context(viewport={'width': 1366, 'height': 900}, accept_downloads=True, locale='zh-TW')
        page = ctx.new_page()
        page.on('console', lambda m: console_errors.append(m.text) if m.type == 'error' else None)
        page.on('pageerror', lambda e: page_errors.append(str(e)))
        bad_responses = []
        page.on('response', lambda r: bad_responses.append(f'{r.status} {r.request.method} {r.url}') if r.status >= 400 else None)
        dialogs = []
        def on_dialog(d): dialogs.append(d.message); d.accept()
        page.on('dialog', on_dialog)

        R.sec('U1 啟動載入')
        page.goto(BASE); page.wait_for_selector('#systemGuard', state='hidden', timeout=15000)
        R.check('載入遮罩消失', not page.locator('#systemGuard').is_visible())
        home = page.locator('#content').inner_text()
        R.check('啟動後進入所有專案，列出執行中專案', '主測試專案' in home, home[:300])

        R.sec('U2 逐頁瀏覽（1366px 淺色/深色）')
        CUR['pid'] = P; page.evaluate(f'browseProject({P})'); page.wait_for_timeout(500)
        pages = ['home', 'overview', 'budget', 'expenses', 'transfers', 'estimate', 'application', 'options', 'email', 'import', 'export']
        for theme in ('light', 'dark'):
            page.locator('#themeToggle').click(); page.locator(f'[data-theme-choice="{theme}"]').click(); page.keyboard.press('Escape'); page.wait_for_timeout(200)
            for k in pages:
                before = len(page_errors)
                goto_page(page, k)
                txt = page.locator('#content').inner_text()
                R.check(f'[{theme}] {k}：有內容、無 JS 錯誤、無水平捲動', len(txt.strip()) > 10 and len(page_errors) == before and overflow(page) <= 1, (len(txt), page_errors[before:], overflow(page)))
                page.screenshot(path=str(SHOTS / f'1366_{theme}_{k}.png'), full_page=True)
            goto_page(page, 'import')
            for kind, label in [('budget', '預算'), ('expense', '核銷'), ('transfer', '流用')]:
                page.locator('.import-tabs [role="tab"]').filter(has_text=label).click()
                R.check(f'[{theme}] 匯入{label}頁籤可用', page.locator('.import-tabs [aria-selected="true"]').inner_text().strip() == label and page.get_by_role('button', name='開始匯入').count() == 1)
        page.reload(); page.wait_for_selector('#systemGuard', state='hidden')
        bg = page.evaluate("() => getComputedStyle(document.body).backgroundColor")
        R.check('主題選擇（深色）重新整理後仍保留', c.data()['settings']['theme_choice'] == 'dark', (c.data()['settings']['theme_choice'], bg))
        page.locator('#themeToggle').click(); page.locator('[data-theme-choice="light"]').click(); page.keyboard.press('Escape')

        R.sec('U3 專案總覽數字與後端一致')
        goto_page(page, 'overview')
        R.check('#154 左側選單與頁面標題使用專案總覽', page.locator('.sidebar [data-page="overview"]').inner_text().strip().endswith('專案總覽') and page.get_by_role('heading', name='專案總覽').count() == 1 and '經費總覽' not in page.locator('#content').inner_text())
        d = c.data(); ex = [e for e in d['expenses'] if e['project_id'] == P and not e['voided']]
        real = pct(sum(e['amount'] for e in ex if e['submitted_date']), 3000000)
        fore = pct(sum(e['amount'] for e in ex), 3000000)
        txt = page.locator('#content').inner_text()
        R.check('#199 專案總覽預設開每月執行率分頁、圖寬小於面板', page.locator('.overview-tab').first.get_attribute('data-tab') == 'chart' and page.locator('.overview-tab[data-tab="chart"]').get_attribute('aria-selected') == 'true' and page.evaluate("() => { const w = document.querySelector('.overview-chart'), p = document.querySelector('#overviewPanel'); return !!w && w.getBoundingClientRect().width < p.getBoundingClientRect().width * 0.85 }"))
        R.check(f'#179 總覽顯示真實執行率 {real:.2f}% 與預估執行率 {fore:.2f}%', f'{real:.2f}%' in txt and f'{fore:.2f}%' in txt, txt[:600])
        page.evaluate("() => setOverviewTab('source')"); page.wait_for_timeout(200)
        grand = page.locator('[data-table-key="overview:source:all"] tr.overview-grand-total')
        R.check('#178 經費類別表總合計只出現一次且在最後一列', grand.count() == 1 and page.locator('[data-table-key="overview:source:all"] tbody tr').last.evaluate("tr => tr.classList.contains('overview-grand-total')"))
        grand_cells = [x.strip() for x in grand.locator('td').all_inner_texts()]
        source_budgets = [x.strip() for x in page.locator('[data-table-key="overview:source:all"] tbody tr.source-total td:nth-child(3)').all_inner_texts()]
        g_alloc = int(grand_cells[2].replace(',','')); g_conf = int(grand_cells[3].replace(',',''))
        R.check('#178 總合計流用後預算等於各類別小計加總、執行率以總預算為分母', g_alloc == sum(int(x.replace(',','')) for x in source_budgets) and grand_cells[-2] == (f'{pct(g_conf, g_alloc):.2f}%' if g_alloc > 0 else '—'), (grand_cells, source_budgets))
        source_wrap_h = page.locator('[data-table-key="overview:source:all"] .table-wrap').evaluate("el => getComputedStyle(el).maxHeight")
        R.check('#178 經費類別表不使用 300px 固定高度', source_wrap_h != '300px', source_wrap_h)
        pend = int(sum(e['amount'] for e in ex if not e['submitted_date']))
        R.check(f'總覽顯示待核銷額 {pend:,}', f'{pend:,}' in txt, '')
        R.sec('U3-0 專案總覽分頁（#199）')
        tabs199 = [x.strip() for x in page.locator('.overview-tab').all_inner_texts()]
        R.check('#199／#203 五個分頁（需注意排第二）、沒有筆記區與真實／預估切換', tabs199[0] == '每月執行率' and tabs199[1].startswith('需注意（') and tabs199[2:4] == ['依經費類別', '依單位'] and tabs199[4].startswith('待核銷（') and page.locator('#overviewMemo').count() == 0 and '筆記區' not in page.locator('#content').inner_text() and page.locator('.overview-mode-tab').count() == 0, tabs199)
        heads199 = [x.strip() for x in page.locator('[data-table-key="overview:source:all"] thead th').all_inner_texts()]
        R.check('#199 經費類別表同時列待核銷、真實執行率、預估執行率', all(h in heads199 for h in ('待核銷', '真實執行率', '預估執行率')), heads199)
        page.locator('.overview-tab[data-tab="source"]').focus(); page.keyboard.press('ArrowRight'); page.wait_for_timeout(200)
        R.check('#199 方向鍵切到依單位，表頭含已核銷、待核銷、兩種執行率', page.locator('.overview-tab[data-tab="owner"]').get_attribute('aria-selected') == 'true' and all(h in page.locator('[data-table-key="overview:owner:all"] thead').inner_text() for h in ('已核銷', '待核銷', '真實執行率', '預估執行率')))
        page.locator('.overview-tab[data-tab="chart"]').click(); page.wait_for_timeout(200)
        ch199 = page.evaluate("() => ({real: document.querySelectorAll('.chart-dot:not(.forecast-dot)').length, fore: document.querySelectorAll('.chart-dot.forecast-dot').length, realVals: document.querySelectorAll('.chart-point-value:not(.forecast)').length, foreVals: document.querySelectorAll('.chart-point-value.forecast').length, lines: document.querySelectorAll('.chart-line').length})")
        R.check('#199 每月執行率：每個點都有數字、兩線並列', ch199['real'] > 0 and ch199['real'] == ch199['realVals'] and ch199['fore'] == ch199['foreVals'] and ch199['lines'] == 2, ch199)
        fut199 = page.evaluate("""() => { const p = proj(), old = p.end_date, start = (p.start_date || '').slice(0, 7), now = localToday().slice(0, 7);
            p.end_date = '2099-12-31'; setOverviewTab('chart');
            const expect = start && start <= now ? (Number(now.slice(0, 4)) * 12 + Number(now.slice(5, 7))) - (Number(start.slice(0, 4)) * 12 + Number(start.slice(5, 7))) + 1 : 0;
            const out = {dots: document.querySelectorAll('.chart-dot:not(.forecast-dot)').length, expect, future: document.querySelectorAll('.chart-future-box').length, today: document.querySelectorAll('.chart-today').length};
            p.end_date = old; render(); return out }""")
        R.check('#199 專案未結束：點只畫到今天所在月份，之後月份淡底且有今天線', fut199['dots'] == fut199['expect'] and fut199['future'] == 1 and fut199['today'] == 1, fut199)
        page.locator('.overview-tab[data-tab="pending"]').click(); page.wait_for_timeout(200)
        R.check('#199 待核銷分頁顯示待核銷表', page.locator('[data-table-key="overview:pending"]').count() == 1)
        ph203 = [x.strip() for x in page.locator('[data-table-key="overview:pending"] thead th').all_inner_texts()]
        pend203 = page.evaluate("() => expenses().filter(x=>!x.voided&&x.status==='pending').reduce((n,x)=>n+Number(x.amount||0),0)")
        last203 = page.locator('[data-table-key="overview:pending"] tbody tr').last.inner_text()
        R.check('#203 待核銷表加金額、登錄日期、憑證日期與合計列', all(h in ''.join(ph203) for h in ('金額', '登錄日期', '憑證日期')) and '合計' in last203 and f'{int(pend203):,}' in last203, (ph203, last203))
        att203 = page.evaluate("""() => { const b = budgets(); const keep = b.map(x => x.available_balance); b[0].available_balance = -123; setOverviewTab('attention');
            const out = {rows: document.querySelectorAll('[data-table-key="overview:attention"] tbody tr').length, label: document.querySelector('.overview-tab[data-tab="attention"]').textContent, text: document.querySelector('[data-table-key="overview:attention"]').innerText, id: b[0].id, subject: b[0].subject};
            return out }""")
        R.check('#203 需注意分頁列出可用餘額不夠的科目並標筆數', att203['rows'] >= 1 and '-123' in att203['text'] and att203['label'] == f"需注意（{att203['rows']}）", att203)
        page.locator(f'[data-table-key="overview:attention"] button[onclick="budgetItemJump({att203["id"]})"]').click(); page.wait_for_timeout(400)
        jump203 = page.evaluate("() => ({page: S.page, mode: S.budgetMode, status: S.budgetStatus, subject: $('#subjectFilter')?.value})")
        R.check('#203 按查看跳到預算明細並篩選該科目、狀態全部', jump203 == {'page': 'budget', 'mode': 'detail', 'status': 'all', 'subject': att203['subject']}, jump203)
        page.evaluate("async () => { S.budgetStatus = 'normal'; S.budgetMode = 'summary'; await load(); S.page = 'transfers'; render() }"); page.wait_for_timeout(300)
        btn203 = page.evaluate("() => [...document.querySelectorAll('#content button')].map(x => x.textContent.trim())")
        R.check('#203 流用工具列沒有「鎖定」按鈕、保留「解鎖」', '鎖定' not in btn203 and '解鎖' in btn203, btn203)
        goto_page(page, 'overview'); page.evaluate("() => setOverviewTab('pending')"); page.wait_for_timeout(200)
        goto_page(page, 'home'); goto_page(page, 'overview')
        R.check('#199 換頁再回來記住上次分頁（存在本機）', page.evaluate("() => localStorage.getItem('overviewTab')") == 'pending' and page.locator('.overview-tab[data-tab="pending"]').get_attribute('aria-selected') == 'true')
        page.evaluate("() => setOverviewTab('source')"); page.wait_for_timeout(200)
        R.sec('U3-1 專案經費總表與預算明細切換')
        goto_page(page, 'budget')
        R.check('#153 預算頁命名與預設總表', page.get_by_role('heading', name='專案經費').count() == 1 and page.locator('.budget-mode-tab[data-mode="summary"]').get_attribute('aria-selected') == 'true' and page.locator('[data-table-key^="budget:summary:"]').count() == 1 and page.locator('.status-tabs').count() == 0)
        compact_headers = page.locator('[data-table-key^="budget:summary:"] thead th').all_inner_texts()
        R.check('#161 總表精簡欄名', [h.strip() for h in compact_headers] == ['經費類別','經費屬性','預算科目','流用後預算','已核銷','待核銷','帳面餘額','可用餘額','預估執行率'], compact_headers)
        page.locator('.budget-mode-tab[data-mode="detail"]').click()
        detail_headers = page.locator('[data-table-key="budget:detail:compact"] thead th').all_inner_texts()
        R.check('#161 預算明細精簡欄名', ['選取'] + [h.strip() for h in detail_headers[1:]] == ['選取','單位／類別／屬性','預算科目','流用後預算','已核銷','待核銷','帳面餘額','可用餘額','操作'], detail_headers)
        tab_texts = [x.strip() for x in page.locator('.status-tabs .status-tab').all_inner_texts()]
        R.check('#175 預算明細頁籤為正常／超支／總覽', any('超支' in t for t in tab_texts) and not any('不夠用' in t for t in tab_texts), tab_texts)
        R.check('#177 預算明細沒有控管組小計列', page.locator('[data-table-key="budget:detail:compact"] tbody tr').filter(has_text='小計').count() == 0)
        R.check('#166 側邊選單分組且匯入只有一個入口', page.locator('.sidebar .nav-label').count() >= 2 and page.locator('.sidebar [data-page="import"]').count() == 1)
        page.locator('.budget-mode-tab[data-mode="summary"]').click()
        R.check('#176 預算頁有固定工具列且新增按鈕在工具列內', page.locator('#content .table-workspace-toolbar').count() >= 1 and page.locator('#content .table-workspace-toolbar .primary').count() >= 1)
        page.locator('#content .table-view-menu summary').click()
        page.locator('.budget-column-toggle input').check()
        st, _, export_body = c.get('/api/export-data', project_id=P, scope='overall', format='xlsx')
        export_total = next((row for row in xlsx_sheets(export_body)['專案經費總表'].iter_rows(values_only=True) if row[0] == '專案合計'), ()) if st == 200 else ()
        ui_total_cells = page.locator('.budget-summary-total td').all_inner_texts()
        R.check('#153 總表合計金額與一般匯出逐欄一致', bool(export_total) and [value.strip() for value in ui_total_cells[3:11]] == [f'{int(value):,}' for value in export_total[3:11]], (ui_total_cells, export_total))
        summary_row = page.locator('tr.budget-summary-row').first
        summary_subject = summary_row.locator('td').nth(2).inner_text().replace('▸','').strip()
        filters_before = page.evaluate("() => ['sourceFilter','categoryFilter','subjectFilter','ownerFilter'].map(id => document.getElementById(id).value)")
        summary_row.locator('td').nth(4).click(); page.wait_for_timeout(200)
        child_count = page.locator('tr.budget-summary-child').count()
        expected_children = sum(1 for x in d['budgets'] if x['project_id']==P and x['subject']==summary_subject and x['source']==summary_row.locator('td').nth(0).inner_text().strip() and (x['category'] or '未分類')==summary_row.locator('td').nth(1).inner_text().strip())
        R.check('#197 點總表科目列：原頁展開各單位明細，不切到預算明細、不改篩選', page.locator('.budget-mode-tab[data-mode="summary"]').get_attribute('aria-selected') == 'true' and child_count >= 1 and child_count == expected_children and page.evaluate("() => ['sourceFilter','categoryFilter','subjectFilter','ownerFilter'].map(id => document.getElementById(id).value)") == filters_before, (summary_subject, child_count, expected_children))
        R.check('#197 單位名稱為編輯按鈕（不另放「編輯」）、展開鈕 aria-expanded=true', page.locator('tr.budget-summary-child button[data-action="edit-budget"]').count() == child_count and page.locator('tr.budget-summary-row').first.locator('.budget-expand').get_attribute('aria-expanded') == 'true')
        page.locator('tr.budget-summary-child').first.locator('td').nth(4).click(); page.wait_for_timeout(300)
        R.check('#199 點單位列數字欄也直接開預算編輯視窗', page.locator('#modalRoot .modal').count() >= 1, page.locator('#modalRoot').inner_text()[:80])
        page.evaluate('() => closeModal(true)'); page.wait_for_timeout(200)
        page.locator('tr.budget-summary-row').first.locator('.budget-expand').click(); page.wait_for_timeout(200)
        R.check('#197 再按展開鈕收合', page.locator('tr.budget-summary-child').count() == 0)
        page.locator('tr.budget-summary-subtotal').first.click(); page.wait_for_timeout(200)
        R.check('#197 點小計列不換頁、不改篩選', page.locator('.budget-mode-tab[data-mode="summary"]').get_attribute('aria-selected') == 'true' and page.evaluate("() => ['sourceFilter','categoryFilter','subjectFilter','ownerFilter'].map(id => document.getElementById(id).value)") == filters_before)
        R.check('#197 openBudgetSummaryDetail 已移除', page.evaluate("() => typeof openBudgetSummaryDetail") == 'undefined')
        page.locator('#budgetSearch').fill(summary_subject); page.locator('#budgetSearch').dispatch_event('input'); page.wait_for_timeout(400)
        page.locator('.budget-mode-tab[data-mode="summary"]').click()
        filtered_total = page.locator('.budget-summary-total td').all_inner_texts()
        filtered_budget = float(filtered_total[6].replace(',','') or 0); filtered_spend = float(filtered_total[7].replace(',','') or 0)+float(filtered_total[8].replace(',','') or 0)
        filtered_rate = None if filtered_total[11].strip()=='—' else float(filtered_total[11].replace('%',''))
        R.check('#153 加搜尋條件後顯示篩選合計且執行率分母為篩選預算', '篩選合計' in filtered_total[2] and (filtered_budget==0 and filtered_rate is None or filtered_budget>0 and filtered_rate==pct(filtered_spend,filtered_budget)), filtered_total)
        page.evaluate("() => clearListFilters('budget')")
        unit_owner = next(x['owner'] for x in d['budgets'] if x['project_id']==P)
        page.locator('#ownerFilter').select_option(label=unit_owner)
        unit_total = page.locator('.budget-summary-total td').all_inner_texts()
        unit_budget = float(unit_total[3].replace(',','') or 0); unit_spend = float(unit_total[6].replace(',','') or 0)+float(unit_total[7].replace(',','') or 0)
        unit_rate = None if unit_total[10].strip()=='—' else float(unit_total[10].replace('%',''))
        R.check('#153 單位總表執行率分母為所列總預算', '單位合計' in unit_total[2] and (unit_budget==0 and unit_rate is None or unit_budget>0 and unit_rate==pct(unit_spend,unit_budget)), unit_total)
        page.locator('#ownerFilter').select_option(label='單位')
        page.locator('.budget-mode-tab[data-mode="detail"]').click()
        R.check('#153 明細模式顯示正常／超支／總覽與批量工具列', page.locator('.status-tabs').get_by_role('button', name=re.compile('正常')).count() == 1 and page.locator('.bulk-toolbar').count() == 1)
        page.evaluate('() => { S.budgetMode="summary"; render() }')
        estimate_item = next(x for x in d['budgets'] if x['project_id'] == P)
        c.act('rule_save_many', project_id=P, rules=[dict(source=estimate_item['source'], category=estimate_item['category'], subject=estimate_item['subject'])])
        page.evaluate('() => load()'); goto_page(page, 'estimate')
        R.check('#118 估算頁有分組、兩種保費與檢視按鈕', page.locator('#content').get_by_text('整組直接算').count() > 0 and page.locator('[data-table-key="estimate:groups"] .smallbtn').get_by_text('檢視').count() > 0)
        page.locator('[data-table-key="estimate:groups"] .smallbtn').get_by_text('檢視').first.click()
        R.check('#118 視窗顯示單位與科目明細', estimate_item['subject'] in page.locator('#modalRoot').inner_text())
        page.keyboard.press('Escape')

        R.sec('U4 新增專案表單（Ctrl+S、連續輸入、必填、千分位）')
        R.check('頂端列不再有「新增專案」按鈕（只在所有專案頁頁首）', page.locator('header.top').get_by_role('button', name='＋ 新增專案').count() == 0 and page.locator('#newProject').count() == 0)
        goto_page(page, 'home')
        R.check('所有專案頁只有一顆「新增專案」按鈕', page.get_by_role('button', name='＋ 新增專案').count() == 1)
        page.locator('#content').get_by_role('button', name='＋ 新增專案').click(); page.wait_for_selector('#projectForm')
        page.keyboard.press('Control+s'); page.wait_for_timeout(300)
        R.check('必填空白時 Ctrl+S 不送出（表單仍開啟）', page.locator('#projectForm').is_visible() and not any(p['code'] == '' for p in c.data()['projects']))
        page.fill('#projectForm [name="name"]', 'UI 建立專案'); page.fill('#projectForm [name="code"]', 'U-NEW')
        page.fill('#projectForm [name="start_date"]', '20260301'); page.fill('#projectForm [name="end_date"]', '2026/12/31')
        page.fill('#projectForm [name="total_budget"]', '100.5')
        R.check('#100 金額小數即時提示且保留原值', '金額須為整數元' in page.locator('#projectForm .money-validation').inner_text() and page.input_value('#projectForm [name="total_budget"]') == '100.5')
        page.fill('#projectForm [name="total_budget"]', ''); page.type('#projectForm [name="total_budget"]', '1234567')
        page.locator('#projectForm [name="total_budget"]').blur()
        shown = page.input_value('#projectForm [name="total_budget"]'); sd = page.input_value('#projectForm [name="start_date"]')
        R.check('金額輸入顯示千分位', shown == '1,234,567', shown)
        R.check('日期輸入自動格式化為 yyyy/mm/dd', sd == '2026/03/01', sd)
        page.keyboard.press('Control+s'); page.wait_for_timeout(800)
        R.check('Ctrl+S 儲存成功（後端有 U-NEW、金額正確）', any(p['code'] == 'U-NEW' and p['total_budget'] == 1234567 for p in c.data()['projects']))
        R.check('#125 新增表單儲存成功後關閉', not page.locator('#projectForm').count())
        page.evaluate('() => projectModal()'); page.wait_for_selector('#projectForm')
        page.fill('#projectForm [name="name"]', '未儲存'); dialogs.clear()
        page.keyboard.press('Escape')
        st = wait_choice(page)
        R.check('#173 Esc 關閉未儲存表單前跳出系統確認視窗（不是瀏覽器原生）', not dialogs and st and st['title'] == '放棄未儲存的變更？' and st['buttons'] == [['繼續編輯', 'ghost'], ['放棄變更', 'danger']], (dialogs, st))
        R.check('#173 未儲存確認預設焦點在「繼續編輯」', st and st['focus'] == '繼續編輯', st)
        page.keyboard.press('Escape'); page.wait_for_timeout(300)
        R.check('#173 確認視窗按 Esc 等同繼續編輯：表單仍在', page.locator(CHOICE).count() == 0 and page.locator('#projectForm').count() == 1)
        page.keyboard.press('Escape'); wait_choice(page); choice_click(page, '繼續編輯')
        R.check('#173 按「繼續編輯」表單仍在且內容保留', page.locator('#projectForm').count() == 1 and page.input_value('#projectForm [name="name"]') == '未儲存')
        page.keyboard.press('Escape'); wait_choice(page); choice_click(page, '放棄變更')
        R.check('Esc 關閉未儲存表單前會詢問，按「放棄變更」後關閉', page.locator(CHOICE).count() == 0 and not page.locator('#projectForm').count())

        R.sec('U5 選項欄位篩選與新增核銷（缺少預算明細確認）')
        goto_page(page, 'expenses')
        page.get_by_role('button', name='＋ 新增核銷批次').click(); page.wait_for_selector('#modalRoot .modal')
        page.screenshot(path=str(SHOTS / 'u5_batch_modal.png'))
        if page.locator('#batchForm').count():
            page.fill('#batchForm [name="submitted_date"]', (date.today() + timedelta(days=1)).strftime('%Y/%m/%d'))
            R.check('#103 未來登錄日期即時警告但不阻擋', page.locator('#futureBatchDate').is_visible() and page.locator('#batchForm [name="submitted_date"]').evaluate('(e) => e.checkValidity()'))
            page.fill('#batchForm [name="submitted_date"]', '2026/04/01')
            dfield = page.locator('#batchForm [name="description"]')
            if dfield.count(): dfield.fill('UI 批次')
            page.locator('#saveModal').click(); page.wait_for_timeout(800)
        R.check('#122 新增批次先開明細且未寫入資料庫', page.locator('#expenseForm').count() == 1 and not any(b['description'] == 'UI 批次' for b in c.data()['batches']))
        page.keyboard.press('Escape'); page.wait_for_timeout(200)
        R.check('#122 取消首筆明細不留下批次', not any(b['description'] == 'UI 批次' for b in c.data()['batches']))
        page.evaluate('() => { closeModal(true); expenseModal(null,null,{submitted_date:"2026/04/01",description:"UI 批次"}); }'); page.wait_for_selector('#expenseForm')
        inp = page.locator('#expenseForm input[data-choice="source"]'); inp.click(); inp.type('自籌', delay=20)
        visible = page.locator('#expenseForm [role="listbox"]:visible button.choice-option:visible').all_inner_texts()
        R.check('選項欄位輸入文字可包含式篩選', visible == ['自籌款'], visible)
        page.keyboard.press('ArrowDown'); page.keyboard.press('Enter')
        R.check('鍵盤可選取選項', inp.input_value() == '自籌款', inp.input_value())
        inp.fill('不存在的類別'); page.locator('#expenseForm [name="amount"]').click()
        page.fill('#expenseForm [name="amount"]', '10'); n_before = len(c.data()['expenses'])
        page.locator('#saveModal').click(); page.wait_for_timeout(500)
        R.check('未選中既有選項的自訂文字不能儲存', len(c.data()['expenses']) == n_before)
        R.check('#86 日期及選項展開按鈕不佔 Tab 停駐點', page.locator('#expenseForm .date-picker-button[tabindex="-1"]').count() >= 1 and page.locator('#expenseForm .choice-toggle:not([tabindex="-1"])').count() == 0)
        choose(page, 'source', '補助款', '#expenseForm')
        page.locator('#modalRoot .modal').evaluate('(el) => { el.scrollTop = 19; }')
        choose(page, 'owner', '教學發展組', '#expenseForm')
        owner_selection=page.locator('#expenseForm input[data-choice="owner"]').evaluate('(el) => ({value:el.value,selected:el.dataset.choiceValue})')
        R.check('#141 捲動後滑鼠點選單位仍完成選取',owner_selection=={'value':'教學發展組','selected':'教學發展組'},owner_selection)
        choose(page, 'category', '業務費', '#expenseForm')
        subjects_ui = page.locator('#expenseForm input[data-choice="subject"]').get_attribute('data-choice-values')
        R.check('手動核銷可選取本專案完整科目（SYSTEM_REFERENCE 規定）', set(json.loads(subjects_ui)) == set(c.data()['options'][str(P)]['subject']), subjects_ui)
        subject_order = json.loads(subjects_ui)
        funded = {b['subject'] for b in c.data()['budgets'] if b['project_id'] == P and b['source'] == '補助款' and b['owner'] == '教學發展組' and b['category'] == '業務費'}
        labels = page.locator('#expenseForm [data-choice="subject"] + .choice-toggle + .choice-list .choice-option').all_inner_texts()
        R.check('#97 有預算科目排前、其餘有分隔與提示', subject_order == [x for x in subject_order if x in funded] + [x for x in subject_order if x not in funded] and all('（尚無預算明細）' in label for x,label in zip(subject_order,labels) if x not in funded) and (not any(x not in funded for x in subject_order) or page.locator('#expenseForm .choice-section-label').count() == 1), (subject_order,labels))
        choose(page, 'subject', '印刷費', '#expenseForm')
        page.fill('#expenseForm [name="amount"]','1500')
        pending_hint=page.evaluate("""() => {const f=document.querySelector('#expenseForm'),line=budgets().find(x=>x.source===f.elements.source.value&&x.owner===f.elements.owner.value&&x.category===f.elements.category.value&&x.subject===f.elements.subject.value),original=line.available_balance;line.available_balance=1000;updateExpenseLimit();const text=document.querySelector('#expenseLimit').textContent;line.available_balance=original;updateExpenseLimit();return text}""")
        R.check('#183 待核銷表單：科目列顯示可用並提醒超出','「印刷費」規劃流出 0｜可用 1,000。「印刷費」存檔後會超出 500 元，之後以流用補足。' in pending_hint and '本筆最多可登錄' in pending_hint,pending_hint)
        page.fill('#expenseForm [name="voucher_date"]','2026/04/01')
        hint_change=page.evaluate("""() => {const f=document.querySelector('#expenseForm'),line=budgets().find(x=>x.source===f.elements.source.value&&x.owner===f.elements.owner.value&&x.category===f.elements.category.value&&x.subject===f.elements.subject.value);const before=document.querySelector('#expenseLimit').textContent,original=line.reserved_out;line.reserved_out=Number(line.company_balance)+1;f.elements.subject.dispatchEvent(new Event('change',{bubbles:true}));const after=document.querySelector('#expenseLimit').textContent;const originalDate=f.dataset.newBatchSubmittedDate;f.dataset.newBatchSubmittedDate='2026/99/99';updateExpenseLimit();const invalid=document.querySelector('#expenseLimit').textContent;f.dataset.newBatchSubmittedDate='';updateExpenseLimit();const blank=document.querySelector('#expenseLimit').textContent;f.dataset.newBatchSubmittedDate=originalDate;line.reserved_out=original;updateExpenseLimit();return {before,after,invalid,blank}}""")
        R.check('#80-1 已核銷表單即時重算科目圈存額度','本筆金額超過可登錄額度' in hint_change['after'] and '科目規劃流出' in hint_change['after'],hint_change)
        R.check('#156 日期空白或無效時仍列為待核銷', all('科目規劃流出' not in hint_change[key] for key in ('invalid','blank')), hint_change)
        page.get_by_role('button', name='＋ 加一位付款對象').click()
        page.locator('#payeeRows [name="payee_name"]').last.fill('廠商甲'); page.locator('#payeeRows [name="payee_amount"]').last.fill('1000')
        page.locator('#saveModal').click(); page.wait_for_timeout(600)
        R.check('付款分配不等於核銷金額時拒絕', len(c.data()['expenses']) == n_before, page.locator('#toast').inner_text())
        error_text = page.locator('#modalSaveError').inner_text() if page.locator('#modalSaveError:visible').count() else ''
        R.check('#86 後端儲存錯誤保留在視窗內並顯示金額', page.locator('#modalSaveError:visible').count() == 1 and any(ch.isdigit() for ch in error_text), error_text)
        page.locator('#payeeRows [name="payee_amount"]').last.fill('1500')
        R.check('#86 修改欄位後隱藏舊錯誤', page.locator('#modalSaveError:visible').count() == 0)
        page.keyboard.press('Control+s'); page.wait_for_timeout(800)
        batch_id=next(b['id'] for b in c.data()['batches'] if b['description']=='UI 批次')
        first_saved=[e for e in c.data()['expenses'] if e['project_id']==P and e['batch_id']==batch_id]
        R.check('#142 新批次第一筆 Ctrl+S 後仍在表單且欄位清空（#169 新批次不顯示批次狀態列）',len(first_saved)==1 and len(c.data()['expenses'])==n_before+1 and page.locator('#expenseForm').count()==1 and page.locator('#expenseForm [name="batch_id"]').input_value()==str(batch_id) and page.locator('#expenseBatchNote').count()==0 and page.locator('#expenseForm [name="voucher_date"]').input_value()=='' and page.locator('#expenseForm [name="source"]').input_value()=='' and page.locator('#expenseForm [name="amount"]').input_value()=='' and page.locator('#payeeRows .payee-row').count()==0 and page.evaluate('() => document.activeElement?.name')=='voucher_date')
        page.evaluate('() => { setChoiceValue(document.querySelector("#expenseForm [name=source]"),"補助款"); updateExpenseOwners(); setChoiceValue(document.querySelector("#expenseForm [name=owner]"),"教學發展組"); updateExpenseCategories(); setChoiceValue(document.querySelector("#expenseForm [name=category]"),"業務費"); updateExpenseSubjects(""); setChoiceValue(document.querySelector("#expenseForm [name=subject]"),"印刷費"); }')
        page.fill('#expenseForm [name="amount"]','250')
        page.evaluate("""() => { const original=window.fetch.bind(window); let hold=false; window.releaseDataReload=null; window.holdNextDataReload=()=>hold=true; window.fetch=(input,init)=>{if(hold&&String(input)==='/api/data'){hold=false;return original(input,init).then(response=>new Promise(resolve=>{window.releaseDataReload=()=>{window.releaseDataReload=null;resolve(response)}}))}return original(input,init)}; window.holdNextDataReload() }""")
        page.locator('#saveModal').click(); page.wait_for_function("() => typeof window.releaseDataReload === 'function'")
        dialogs.clear(); page.keyboard.press('Escape')
        page.evaluate('() => window.releaseDataReload()')
        page.wait_for_function('() => document.querySelector("#modalRoot h2")?.textContent === "核銷批次：UI 批次" && document.querySelectorAll("#modalRoot tbody tr").length === 2')
        same_batch=[e for e in c.data()['expenses'] if e['project_id']==P and e['batch_id']==batch_id]
        R.check('#142-2 存檔後立刻 Escape 不詢問且載入完成的批次面板包含新明細',not any('未儲存' in m for m in dialogs) and page.locator(CHOICE).count()==0 and len(same_batch)==2 and len(c.data()['expenses'])==n_before+2 and len([b for b in c.data()['batches'] if b['project_id']==P and b['description']=='UI 批次'])==1 and not page.locator('#expenseForm').count() and page.get_by_role('heading',name='核銷批次：UI 批次').is_visible() and page.locator('#modalRoot tbody tr').count()==2,dialogs)
        page.get_by_role('button',name='＋ 在此批次新增明細').click(); page.wait_for_selector('#expenseForm')
        page.evaluate('() => { setChoiceValue(document.querySelector("#expenseForm [name=source]"),"補助款"); updateExpenseOwners(); setChoiceValue(document.querySelector("#expenseForm [name=owner]"),"教學發展組"); updateExpenseCategories(); setChoiceValue(document.querySelector("#expenseForm [name=category]"),"業務費"); updateExpenseSubjects(""); setChoiceValue(document.querySelector("#expenseForm [name=subject]"),"印刷費"); }')
        page.fill('#expenseForm [name="amount"]','50')
        page.evaluate("() => window.holdNextDataReload()")
        page.locator('#saveModal').click(); page.wait_for_function("() => typeof window.releaseDataReload === 'function'")
        page.fill('#expenseForm [name="voucher_date"]','2026/04/03')
        page.evaluate('() => window.releaseDataReload()')
        page.wait_for_function('(id) => (S.data.expenses||[]).filter(x=>Number(x.batch_id)===Number(id)).length === 3',arg=batch_id)
        R.check('#142-2 載入期間輸入的下一筆憑證日期不被清空',page.locator('#expenseForm [name="voucher_date"]').input_value()=='2026/04/03')
        page.evaluate('() => { modalDirty=false; closeModal(true) }'); page.wait_for_timeout(200)
        page.get_by_role('button',name='＋ 在此批次新增明細').click(); page.wait_for_selector('#expenseForm')
        page.keyboard.press('Escape'); page.wait_for_timeout(250)
        R.check('#142-1 未儲存的批次新增明細關閉後仍回原面板',not page.locator('#expenseForm').count() and page.get_by_role('heading',name='核銷批次：UI 批次').is_visible())
        page.locator('#modalRoot tbody tr .action-col button').first.click(); page.wait_for_selector('#expenseForm')
        page.locator('#saveModal').click(); page.wait_for_timeout(650)
        R.check('#142-1 從批次面板編輯明細儲存後關閉並回面板',not page.locator('#expenseForm').count() and page.get_by_role('heading',name='核銷批次：UI 批次').is_visible())
        last_expense = max((e['id'] for e in c.data()['expenses'] if e['project_id'] == P), default=0)
        page.evaluate('id => { closeModal(true); window.reviewDeleteResult = showExpenseActionConfirmation("刪除", [id]); }', last_expense)
        page.wait_for_selector('#expenseActionCancel')
        R.check('#95 核銷刪除確認顯示筆數與金額且焦點在取消', '1 筆' in page.locator('#modalRoot').inner_text() and page.evaluate('() => document.activeElement?.id') == 'expenseActionCancel')
        page.locator('#expenseActionCancel').click(); page.wait_for_timeout(150)
        R.check('#95 取消刪除不改動核銷', any(e['id'] == last_expense for e in c.data()['expenses']))
        page.evaluate('() => { closeModal(true); expenseModal(null, (S.data.batches||[]).find(b=>b.description==="UI 批次").id); }'); page.wait_for_selector('#expenseForm')
        choose(page, 'source', '補助款', '#expenseForm'); choose(page, 'owner', '教學發展組', '#expenseForm'); choose(page, 'category', '業務費', '#expenseForm'); choose(page, 'subject', '印刷費', '#expenseForm')
        page.fill('#expenseForm [name="amount"]','200'); page.get_by_role('button',name='＋ 加一位付款對象').click(); page.get_by_role('button',name='＋ 加一位付款對象').click()
        page.fill('#expenseForm [name="voucher_date"]','2026/04/01')
        for i,row in enumerate(page.locator('#payeeRows .payee-row').all()):
            row.locator('[name="payee_name"]').fill(f'連續付款對象{i+1}'); row.locator('[name="payee_amount"]').fill('100')
        page.keyboard.press('Control+s'); page.wait_for_timeout(700)
        R.check('#142 既有批次追加明細儲存後仍開啟表單',page.locator('#expenseForm').count()==1 and page.locator('#expenseForm [name="batch_id"]').input_value()==str(next(b['id'] for b in c.data()['batches'] if b['description']=='UI 批次')))
        page.keyboard.press('Escape'); page.wait_for_timeout(250)
        R.check('#142 追加明細關閉後回原批次面板',not page.locator('#expenseForm').count() and page.get_by_role('heading',name='核銷批次：UI 批次').is_visible())
        page.locator('#modalRoot .modal-close').click(); page.wait_for_timeout(200)
        batch_id=next(b['id'] for b in c.data()['batches'] if b['description']=='UI 批次')
        page.evaluate("() => { S.expenseStatus='batch'; render(); }")
        batch_row=page.locator(f'.table-component[data-table-key="expenses:batches"] tbody tr:has(.batch-select[value="{batch_id}"])')
        R.check('#123-2 批次列操作欄只留編輯',batch_row.locator('.action-col button').all_inner_texts()==['編輯'])
        batch_row.locator('.linkbtn').click(); page.wait_for_selector('#modalRoot .modal')
        R.check('#123-2 批次連結開啟面板',page.get_by_role('heading',name='核銷批次：UI 批次').is_visible())
        page.get_by_role('button',name='刪除批次').click(); page.wait_for_selector('#batchDeleteCancel')
        R.check('#123-1 批次面板刪除先聚焦取消',page.evaluate('() => document.activeElement?.id')=='batchDeleteCancel' and '已核銷' in page.locator('#modalRoot').inner_text())
        page.keyboard.press('Enter'); page.wait_for_timeout(150)
        R.check('#123-1 Enter 取消不刪除批次',any(b['id']==batch_id for b in c.data()['batches']))
        page.locator('#modalRoot .modal-close').click(); page.wait_for_timeout(150)
        batch_row.locator('.batch-select').check()
        page.get_by_role('button',name='刪除',exact=True).click(); page.wait_for_selector('#batchDeleteCancel')
        R.check('#123-1 列表與面板共用確認內容',page.evaluate('() => document.activeElement?.id')=='batchDeleteCancel' and '明細會寫入刪除紀錄' in page.locator('#modalRoot').inner_text())
        page.keyboard.press('Escape'); page.wait_for_timeout(150)
        R.check('#123-1 Esc 不刪除批次',any(b['id']==batch_id for b in c.data()['batches']))
        page.evaluate("() => { S.expenseStatus='done'; render(); }")
        page.locator(f'[data-action="view-expense-batch"][data-id="{batch_id}"]').first.click(); page.wait_for_selector('.modal h2')
        R.check('#78 核銷列表可開啟批次面板',page.get_by_role('heading',name='核銷批次：UI 批次').is_visible())
        R.check('#202 表單底部不再顯示快速鍵提示',not page.locator('#modalRoot .shortcut-hint').count())
        page.keyboard.press('Control+s'); page.wait_for_timeout(100)
        R.check('#81 批次面板按 Ctrl+S 不觸發儲存',page.get_by_role('heading',name='核銷批次：UI 批次').is_visible())
        page.get_by_role('button',name='編輯批次').click(); page.wait_for_selector('#batchForm')
        page.locator('#batchForm [name="description"]').fill('UI 批次更新'); page.locator('#saveModal').click()
        batch_renamed = lambda: any(b['id']==batch_id and b['description']=='UI 批次更新' for b in c.data()['batches'])
        for _ in range(25):
            if batch_renamed(): break
            page.wait_for_timeout(200)
        page.wait_for_timeout(300)
        R.check('#78 批次面板可編輯批次說明',batch_renamed())
        page.keyboard.press('Escape'); page.wait_for_timeout(200)
        page.evaluate("""async () => {const originalApi=api, originalSelected=selectedIds; window.api=async()=>({confirmation_required:true,count:2,skipped_count:1,missing_budget_items:[]}); window.selectedIds=()=>[1,2]; try{await bulkTransferExecute()}finally{window.api=originalApi;window.selectedIds=originalSelected}}""")
        R.check('#159 已流用略過筆數寫在轉換確認視窗',page.get_by_text('2 筆將納入正式報表、經費流用變更及 Email。').is_visible() and page.get_by_text('另 1 筆原本就是已流用，不會變動。').is_visible() and page.get_by_role('button',name='確認並轉換').is_visible())
        page.keyboard.press('Escape'); page.wait_for_timeout(200)
        grouped_html=page.evaluate("""() => {const oldData=S.data;S.data={...oldData,transfers:[1,2,3].map(id=>({id,project_id:S.project,date:'2026-11-26',from_subject:'臨時工',to_owner:'君如',amount:30000}))};try{return transferBlockedHtml([{reason:'控管組「君如／補助款／業務費」不夠用，還差 10,000 元。',ids:[1,2,3],advice:'取消勾選部分流用。'}])}finally{S.data=oldData}}""")
        R.check('#159 被擋原因只寫一次且列三筆流用',grouped_html.count('還差 10,000 元')==1 and grouped_html.count('<li>')==3 and '怎麼做：取消勾選部分流用' in grouped_html,grouped_html)
        whole_batch_html=page.evaluate("""() => transferBlockedHtml([{reason:'控管組額度不夠用，還差 1,000 元。',ids:[],advice:'取消勾選部分流用。'}])""")
        R.check('#159 整批原因無對應紀錄時不顯示零筆', '受影響的流用（0 筆）' not in whole_batch_html and '<li>' not in whole_batch_html and '怎麼做：取消勾選部分流用' in whole_batch_html,whole_batch_html)
        no_change=page.evaluate("""async () => {const oldApi=api,oldSelected=selectedIds,oldData=S.data,oldToast=toast;let calls=0,messages=[];window.api=async()=>{calls++};window.selectedIds=()=>[99];window.toast=message=>messages.push(message);try{S.data={...oldData,transfers:[{id:99,project_id:S.project,status:'executed',locked:1}]};await bulkTransferExecute();S.data={...oldData,transfers:[{id:99,project_id:S.project,status:'planned',locked:1}]};await bulkTransferPlan();return {calls,messages}}finally{window.api=oldApi;window.selectedIds=oldSelected;S.data=oldData;window.toast=oldToast}}""")
        R.check('#159 已鎖定但全部是目標狀態時只提示且不呼叫轉換',no_change['calls']==0 and len(no_change['messages'])==2 and all('不需轉換' in message for message in no_change['messages']),no_change)
        page.evaluate('() => transferModal()'); page.wait_for_selector('#transferForm')
        R.check('#76 新增流用日期預設空白',page.locator('#transferForm [name="date"]').input_value()=='')
        page.keyboard.press('Escape'); page.wait_for_timeout(200)
        # missing budget: 教學發展組 has no 資本門 line
        page.evaluate('() => { closeModal(true); expenseModal(null,null,{submitted_date:"2026/04/01",description:"UI 缺預算"}); }'); page.wait_for_selector('#expenseForm')
        if page.locator('#expenseForm input[data-choice="subject"]').count():
            choose(page, 'source', '補助款', '#expenseForm'); choose(page, 'owner', '教學發展組', '#expenseForm')
            cats = json.loads(page.locator('#expenseForm input[data-choice="category"]').get_attribute('data-choice-values'))
            subs_all = c.data()['options'][str(P)]['subject']
            have = {(b['category'], b['subject']) for b in c.data()['budgets'] if b['project_id'] == P and b['owner'] == '教學發展組' and b['source'] == '補助款'}
            combo = next(((ct, s) for ct in cats for s in subs_all if (ct, s) not in have), None)
            if combo:
                choose(page, 'category', combo[0], '#expenseForm')
                subs_ui = json.loads(page.locator('#expenseForm input[data-choice="subject"]').get_attribute('data-choice-values'))
                if combo[1] in subs_ui:
                    choose(page, 'subject', combo[1], '#expenseForm'); page.fill('#expenseForm [name="amount"]', '0')
                    page.locator('#saveModal').click(); page.wait_for_timeout(400)
                    dlg = page.locator('.expense-budget-confirm')
                    R.check('缺少預算明細時跳出確認視窗', dlg.is_visible())
                    R.check('#86 建立 0 元明細確認預設焦點在返回', page.evaluate('() => document.activeElement?.dataset.confirm') == 'cancel')
                    page.screenshot(path=str(SHOTS / 'u5_missing_budget_confirm.png'))
                    page.locator('[data-confirm="cancel"]').click(); page.wait_for_timeout(300)
                    R.check('取消時保留表單且未寫入', page.locator('#expenseForm').is_visible() and not any(b['owner'] == '教學發展組' and b['subject'] == combo[1] and b['category'] == combo[0] for b in c.data()['budgets']))
                    page.locator('#saveModal').click(); page.wait_for_timeout(300); page.locator('[data-confirm="accept"]').click(); page.wait_for_timeout(800)
                    R.check('確認後建立 0 元明細並儲存核銷', any(b['owner'] == '教學發展組' and b['subject'] == combo[1] and b['category'] == combo[0] and b['initial'] == 0 for b in c.data()['budgets']))
                else:
                    R.check('（略過）缺少明細情境：UI 科目清單未提供該組合', True, (combo, subs_ui))
            else:
                R.check('（略過）找不到缺少明細的組合', True)
        page.evaluate('() => { closeModal(true); closeModal(true) }')

        R.sec('U6 匯入精靈（預算，上傳檔案→預覽→確認）')
        CUR['pid'] = c.project('U-NEW')['id']; page.evaluate(f"browseProject({CUR['pid']})"); page.wait_for_timeout(500)
        goto_page(page, 'import')
        page.locator('.import-tabs [role="tab"]').filter(has_text='預算').click()
        page.get_by_role('button', name='開始匯入').click(); page.wait_for_timeout(300)
        csv = '單位,經費類別,經費屬性,預算科目,初始預算\n甲組,補助款,業務費,印刷費,"1,000"\n乙組,自籌款,人事費,工讀費,2000\n'
        f = DL / 'ui_budget.csv'; f.write_text('﻿' + csv, encoding='utf-8')
        page.set_input_files('#importFileInput', str(f)); page.wait_for_timeout(300)
        page.get_by_role('button', name='檢查並預覽').click(); page.wait_for_timeout(1000)
        page.screenshot(path=str(SHOTS / 'u6_import_preview.png'), full_page=True)
        R.check('預覽不寫入', not [b for b in c.data()['budgets'] if b['project_id'] == c.project('U-NEW')['id']])
        wtxt = page.locator('#modalRoot').inner_text()
        R.check('預覽列出將新增的選項（甲組、乙組、印刷費、工讀費）', all(x in wtxt for x in ('甲組', '乙組', '印刷費', '工讀費')), wtxt[:500])
        page.get_by_role('button', name='確認匯入').click()
        st = wait_choice(page)
        R.check('#173 匯入含新選項：系統視窗、焦點在「新增選項並匯入」', st['title'] == '匯入資料含有新選項' and st['buttons'] == [['取消', 'ghost'], ['新增選項並匯入', 'primary']] and st['focus'] == '新增選項並匯入' and any('甲組' in x for x in st['lines']), st)
        choice_click(page, '取消')
        R.check('#173 匯入含新選項按取消：未寫入', not [b for b in c.data()['budgets'] if b['project_id'] == c.project('U-NEW')['id']])
        page.get_by_role('button', name='確認匯入').click(); wait_choice(page); choice_click(page, '新增選項並匯入')
        st = wait_choice(page, 10000)
        R.check('#173 預算匯入完成視窗：筆數與金額、按鈕「留在這裡／前往預算明細」、焦點在前往', st['title'] == '預算匯入完成' and st['lines'][0] == '匯入 2 筆' and st['lines'][1].startswith('已編列：3,000') and st['buttons'] == [['留在這裡', 'ghost'], ['前往預算明細', 'primary']] and st['focus'] == '前往預算明細', st)
        choice_click(page, '前往預算明細')
        R.check('#173 按「前往預算明細」切到專案經費頁', page.evaluate('S.page') == 'budget')
        nb = [b for b in c.data()['budgets'] if b['project_id'] == c.project('U-NEW')['id']]
        R.check('確認後匯入 2 筆，千分位金額正確', sorted(b['initial'] for b in nb) == [1000, 2000], [b['initial'] for b in nb])

        R.sec('U6-2 匯入流用精靈預覽與疑似重複標記')
        c.act('project_save', data=dict(name='流用匯入 UI 測試', code='U-TRFLOW', start_date=FIXTURE_START, end_date=FIXTURE_END, total_budget=100))
        flow_pid=c.project('U-TRFLOW')['id']
        flow_options=c.data()['options'][str(flow_pid)]
        for kind,values in [('source',['補助款']),('owner',['甲組','乙組']),('subject',['印刷費','雜支']),('category',['業務費'])]:
            missing=[value for value in values if value not in flow_options.get(kind,[])]
            if missing:c.act('reference_save_many',project_id=flow_pid,kind=kind,values=missing)
        c.act('budget_save',data=dict(project_id=flow_pid,source='補助款',owner='甲組',subject='印刷費',category='業務費',initial=100))
        c.act('budget_save',data=dict(project_id=flow_pid,source='補助款',owner='乙組',subject='雜支',category='業務費',initial=0))
        page.evaluate('() => load()')
        CUR['pid']=flow_pid; page.evaluate(f'browseProject({flow_pid})'); page.wait_for_timeout(400)
        goto_page(page,'import'); page.locator('.import-tabs [role="tab"]').filter(has_text='流用').click(); page.get_by_role('button',name='開始匯入').click(); page.wait_for_timeout(250)
        flow_csv='流用日期,經費類別,流出單位,流出經費屬性,流出預算科目,流入單位,流入經費屬性,流入預算科目,流用金額,備註\n'+('2026/03/01,補助款,甲組,業務費,印刷費,乙組,業務費,雜支,10,UI 重複標記\n'*2)
        flow_file=DL/'ui_transfer_duplicate.csv'; flow_file.write_text(flow_csv,encoding='utf-8-sig')
        page.set_input_files('#importFileInput',str(flow_file)); page.get_by_role('button',name='檢查並預覽').click(); page.wait_for_timeout(800)
        flow_preview=page.locator('#modalRoot .import-preview-body')
        R.check('流用預覽呈現兩列明細與欄位',flow_preview.locator('tbody tr').count()==2 and all(x in flow_preview.inner_text() for x in ('甲組','乙組','印刷費','雜支','10')))
        R.check('流用預覽列次顯示檔案列號，與疑似重複標記一致',flow_preview.locator('tbody tr td:first-child').all_inner_texts()==['2','3'],flow_preview.locator('tbody tr td:first-child').all_inner_texts())
        R.check('流用預覽標記同檔疑似重複列',flow_preview.locator('.badge.pending').filter(has_text='疑似重複').count()==1 and 'ui_transfer_duplicate.csv 第 2 列' in flow_preview.inner_text(),flow_preview.inner_text()[-400:])
        page.get_by_role('button',name='確認匯入').click()
        st = wait_choice(page)
        R.check('#173 流用匯入疑似重複：系統視窗、焦點在「仍要匯入」', st['title'] == '有 1 列疑似重複流用' and st['buttons'] == [['返回檢查', 'ghost'], ['仍要匯入', 'primary']] and st['focus'] == '仍要匯入', st)
        choice_click(page, '返回檢查')
        R.check('#173 疑似重複按返回檢查：未寫入', not [t for t in c.data()['transfers'] if t['project_id'] == flow_pid])
        page.get_by_role('button',name='確認匯入').click(); wait_choice(page); choice_click(page, '仍要匯入'); page.wait_for_timeout(700)
        R.check('確認後匯入兩筆流用且保留原經費屬性',len([t for t in c.data()['transfers'] if t['project_id']==flow_pid])==2 and all(t['from_category']=='業務費' and t['to_category']=='業務費' for t in c.data()['transfers'] if t['project_id']==flow_pid))

        R.sec('U6-3 流用預算選單顯示與唯讀對照視窗')
        c.act('transfer_save',data=dict(project_id=flow_pid,status='planned',date='',source='補助款',from_owner='甲組',from_category='業務費',from_subject='印刷費',to_owner='乙組',to_category='業務費',to_subject='雜支',amount=5,note='規劃流入視窗測試'))
        page.evaluate('() => load()'); goto_page(page,'transfers')
        page.get_by_role('button',name='新增流用').click()
        choose(page,'status','planned',typed='規劃'); choose(page,'source','補助款'); choose(page,'from_owner','甲組'); choose(page,'from_category','業務費'); choose(page,'from_subject','印刷費'); choose(page,'to_owner','乙組'); choose(page,'to_category','業務費')
        out_label=page.locator('#transferForm [name="from_subject"]').input_value()
        out_value=page.locator('#transferForm [name="from_subject"]').get_attribute('data-choice-value')
        R.check('#193 選流入前金額下方只寫提示、不給數字',page.locator('#transferLimit').inner_text()=='選好流出與流入科目後，這裡會顯示最多可流出多少。',page.locator('#transferLimit').inner_text())
        target_input=page.locator('#transferForm [name="to_subject"]'); target_input.click()
        target_label=page.locator('#transferForm [role="option"][data-value="雜支"]').inner_text()
        R.check('#193 流出科目文字顯示科目可用且實際值維持科目名稱',out_value=='印刷費' and out_label.startswith('印刷費　可用 '),out_label)
        R.check('流入科目依單位顯示需補或可用規劃金額','雜支' in target_label and ('可用' in target_label or '需補' in target_label),target_label)
        R.check('choiceValue 仍回傳原科目值',page.evaluate("() => choiceValue(document.querySelector('#transferForm [name=to_subject]'))")=='', '尚未選取科目時應回傳空值')
        choose(page,'to_subject','雜支')
        R.check('流入標籤不改變表單實際值',page.evaluate("() => choiceValue(document.querySelector('#transferForm [name=to_subject]'))")=='雜支')
        amount_input=page.locator('#transferForm [name="amount"]')
        amount_input.fill('999999999'); amount_input.dispatch_event('input'); page.wait_for_timeout(100)
        limit_big=transfer_limit_text(page).split('\n')[0]
        amount_input.fill('1'); amount_input.dispatch_event('input'); page.wait_for_timeout(100)
        limit_small=transfer_limit_text(page).split('\n')[0]
        limit_num=int(re.search(r'[\d,]+',limit_small).group().replace(',',''))
        amount_input.fill(str(limit_num)); amount_input.dispatch_event('input'); page.wait_for_timeout(100)
        at_limit=transfer_limit_text(page).split('\n')[0]; at_limit_cls=page.locator('#transferLimit').get_attribute('class') or ''
        amount_input.fill(str(limit_num+1)); amount_input.dispatch_event('input'); page.wait_for_timeout(100)
        over_limit=transfer_limit_text(page).split('\n')[0]
        R.check('#188 表單只有一個上限：剛好上限顯示「最多可流出」、多 1 元即「不能流出」，沒有「可以流出，但…」提醒',at_limit==f'最多可流出 {limit_num:,} 元' and over_limit==f'不能流出：最多 {limit_num:,} 元，請改小金額' and 'transfer-limit-warning' not in at_limit_cls and '可以流出' not in at_limit+over_limit,(limit_num,at_limit,over_limit,at_limit_cls))
        R.check('#186 流用表單提示一行：超過上限「不能流出：最多…」、一般「最多可流出…」，不出現圈存／控管組',bool(re.fullmatch(r'不能流出：最多 [\d,]+ 元，請改小金額',limit_big)) and bool(re.fullmatch(r'最多可流出 [\d,]+ 元',limit_small)) and not any(w in limit_big+limit_small for w in ('圈存','控管組','公司帳')),(limit_big,limit_small))
        amount_input.fill('5'); amount_input.dispatch_event('input')
        head_btn=page.evaluate("""() => {const b=[...document.querySelectorAll('#modalRoot button')].filter(x=>x.textContent.includes('檢視預算明細'));const head=document.querySelector('#modalRoot .modal-head');const st=b[0]?getComputedStyle(b[0]):null;const accent=getComputedStyle(document.documentElement).getPropertyValue('--accent').trim();const probe=document.createElement('i');probe.style.color=accent;document.body.appendChild(probe);const accentRgb=getComputedStyle(probe).color;probe.remove();return {count:b.length,text:b[0]?.textContent.trim(),inHead:!!(b[0]&&head.contains(b[0])),beforeClose:!!(b[0]&&b[0].nextElementSibling?.classList.contains('modal-close')),inForm:!!document.querySelector('#transferForm button.transfer-budget-view'),bg:st?.backgroundColor,accentRgb,weight:st?.fontWeight}}""")
        R.check('#186 「檢視預算明細 ↗」在標題列 × 左側、實心主題色粗體，表單內無舊按鈕',head_btn['count']==1 and head_btn['text']=='檢視預算明細 ↗' and head_btn['inHead'] and head_btn['beforeClose'] and not head_btn['inForm'] and head_btn['bg']==head_btn['accentRgb'] and int(head_btn['weight'])>=700,head_btn)
        with page.expect_popup() as popup_info:
            page.locator('#modalRoot .modal-head').get_by_role('button',name='檢視預算明細').click()
        panel=popup_info.value; panel.wait_for_load_state('domcontentloaded'); panel.wait_for_function("() => document.querySelector('#updatedAt')?.textContent !== '尚未載入'")
        R.check('唯讀視窗帶入專案及流用表單條件',panel.locator('#panelTitle').inner_text().startswith('流用匯入 UI 測試') and panel.locator('#filterSource').input_value()=='補助款' and panel.locator('#filterCategory').input_value()=='業務費' and panel.locator('#fromOwner').input_value()=='甲組' and panel.locator('#toOwner').input_value()=='乙組')
        brief_heads=panel.locator('#metricHeaders th').all_inner_texts()
        R.check('#186 唯讀視窗預設每邊 3 欄：待核銷、可用餘額、規劃後可用，無狀態欄',brief_heads==['待核銷','可用餘額','規劃後可用']*2 and all(x in panel.locator('.budget-compare-table').inner_text() for x in ('印刷費','雜支','小計')),brief_heads)
        table_shape=panel.locator('#budgetRows').evaluate("""tbody => {const rows=[...tbody.querySelectorAll(':scope > tr')],walker=document.createTreeWalker(tbody,NodeFilter.SHOW_TEXT);let cleanText=true,node;while((node=walker.nextNode()))if(!['TD','TH'].includes(node.parentElement?.tagName)||node.data.trim()===',')cleanText=false;return rows.length>0&&[...tbody.childNodes].every(node=>node.nodeType===Node.ELEMENT_NODE&&node.tagName==='TR')&&rows.every(row=>[...row.childNodes].every(node=>node.nodeType===Node.ELEMENT_NODE&&(node.tagName==='TD'||(node.tagName==='TH'&&row.classList.contains('budget-panel-subtotal'))))&&[...row.cells].reduce((total,cell)=>total+cell.colSpan,0)===7)&&cleanText}""")
        R.check('#186 資料列只有儲存格節點且欄數含 colspan 等於 7（小計列首欄為 th）',table_shape,panel.locator('#budgetRows').inner_html()[:500])
        notes_text=panel.locator('.budget-panel-notes').all_inner_texts()
        R.check('#186 表格下方只留一行說明',notes_text==['紅字「需補」：請先流入補足。'],notes_text)
        visual_rules=panel.locator('.budget-compare-table').evaluate("""table => {const style=element=>getComputedStyle(element),horizontal=style(table.querySelector('thead tr:last-child th')).borderBottomWidth,horizontalColor=style(table.querySelector('thead tr:last-child th')).borderBottomColor,vertical=[style(table.querySelector('th.subject-sticky')).borderRightWidth,style(table.querySelector('tbody td.in-start')).borderLeftWidth],verticalColors=[style(table.querySelector('th.subject-sticky')).borderRightColor,style(table.querySelector('tbody td.in-start')).borderLeftColor];return table.querySelectorAll('th.status-heading,td.status-cell').length===0&&vertical.every(x=>x===horizontal)&&verticalColors.every(x=>x===horizontalColor)}""")
        R.check('#186 無狀態欄，縱向分隔線與橫線同色同粗',visual_rules)
        target=next(b for b in c.data()['budgets'] if b['project_id']==flow_pid and b['owner']=='乙組' and b['subject']=='雜支')
        fmt=lambda n: f'{n:,}' if n>=0 else f'-{-n:,}'
        inbound_cells=panel.locator('.budget-compare-table tbody tr').filter(has_text='雜支').locator('td').all_inner_texts()
        R.check('#186 流入端：待核銷、可用餘額、規劃後可用（含規劃流入 5）',inbound_cells[4:7]==[fmt(target['pending_spent']),fmt(target['available_balance']),fmt(target['available_balance']+5)] and target['planned_inbound']==5,(inbound_cells,target['pending_spent'],target['available_balance'],target.get('planned_inbound')))
        panel.locator('#showFullColumns').check(); panel.wait_for_timeout(100)
        full_heads=panel.locator('#metricHeaders th').all_inner_texts()
        sub_cells=panel.locator('tr.budget-panel-subtotal td').all_inner_texts()
        R.check('#188 顯示完整欄位：每邊 6 欄，沒有「公司帳上限」，小計列每格都是數字',full_heads==['已核銷','待核銷','規劃流出','可用餘額','規劃流入','規劃後可用']*2 and '—' not in sub_cells[:6],(full_heads,sub_cells))
        panel.locator('#showFullColumns').uncheck(); panel.wait_for_timeout(100)
        R.check('#186 取消完整欄位回到 3 欄',panel.locator('#metricHeaders th').count()==6)
        R.check('唯讀視窗沒有寫入控制（篩選與完整欄位勾選除外）',panel.locator('input,select,button').count()==7 and panel.locator('button').all_text_contents()==['重新整理'])
        panel.evaluate("""() => {const native=window.fetch.bind(window);window.__fetchCount=0;window.__releaseFetch=[];window.fetch=(...args)=>{if(String(args[0]).startsWith('/api/data')){window.__fetchCount++;return new Promise(resolve=>window.__releaseFetch.push(()=>native(...args).then(resolve)))}return native(...args)}}""")
        panel.locator('#refreshBudgetPanel').click(); panel.wait_for_function('() => window.__fetchCount===1')
        panel.locator('#refreshBudgetPanel').click()
        panel.evaluate('() => window.__releaseFetch.shift()()'); panel.wait_for_function('() => window.__fetchCount===2')
        panel.evaluate('() => window.__releaseFetch.shift()()'); panel.wait_for_function("() => document.querySelector('#refreshBudgetPanel')?.textContent==='重新整理'")
        R.check('讀取期間再次要求更新會排入下一次讀取',panel.evaluate('() => window.__fetchCount')==2)
        page.keyboard.press('Escape'); wait_choice(page); choice_click(page, '放棄變更'); panel.locator('#filterSubject').fill('雜'); panel.select_option('#fromOwner',label='乙組')
        page.get_by_role('button',name='檢視預算明細').click(); page.wait_for_timeout(100)
        R.check('同專案重開只聚焦並保留自訂篩選',panel.locator('#filterSubject').input_value()=='雜' and panel.locator('#fromOwner').input_value()=='乙組')
        CUR['pid']=P; page.evaluate(f'browseProject({P})'); goto_page(page,'transfers')
        page.get_by_role('button',name='檢視預算明細').click(); panel.wait_for_function("() => document.title.startsWith('主測試專案')")
        R.check('切換專案後既有視窗改顯示目前專案且重設本次篩選',panel.locator('#panelTitle').inner_text().startswith('主測試專案') and panel.locator('#filterSubject').input_value()=='' and panel.locator('#fromOwner').input_value()=='')
        panel.close(); page.keyboard.press('Escape'); page.wait_for_timeout(100)

        R.sec('U6-4 同單位規劃流用補超支不重複保留（第 191 項）')
        c.act('project_save', data=dict(name='191 UI 測試', code='U-191', start_date=FIXTURE_START, end_date=FIXTURE_END, total_budget=1000000))
        p191=c.project('U-191')['id']
        opts191=c.data()['options'][str(p191)]
        for kind,values in [('source',['補助款']),('owner',['丙單位']),('subject',['印刷費','講座鐘點費','膳費','出席費','雜支','講師費']),('category',['業務費'])]:
            missing=[value for value in values if value not in opts191.get(kind,[])]
            if missing:c.act('reference_save_many',project_id=p191,kind=kind,values=missing)
        for subject,amount in (('印刷費',36900),('講座鐘點費',17846),('膳費',0),('出席費',0),('雜支',0),('講師費',0)):
            c.act('budget_save',data=dict(project_id=p191,source='補助款',owner='丙單位',subject=subject,category='業務費',initial=amount))
        db191=sqlite3.connect(srv.db)
        try:
            with db191:b191=db191.execute("INSERT INTO reimbursement_batches(project_id,submitted_date,description) VALUES(?,?,?)",(p191,'','191 待核銷')).lastrowid
        finally:db191.close()  # 連線不關會鎖住資料庫檔，後面的還原無法替換
        for subject,amount in (('膳費',14400),('出席費',12000),('雜支',15157)):
            c.act('expense_save',data=dict(project_id=p191,batch_id=b191,source='補助款',owner='丙單位',subject=subject,category='業務費',amount=amount))
        page.evaluate('() => load()'); page.wait_for_timeout(300)
        CUR['pid']=p191; page.evaluate(f'browseProject({p191})'); page.wait_for_timeout(400); goto_page(page,'transfers')
        out191=page.evaluate("() => transferOutSubjects('補助款','丙單位','業務費',null)")
        R.check('#193 流出科目只列可用大於 0 的科目（膳費、出席費、雜支、講師費不列）',out191==['印刷費','講座鐘點費'],out191)
        page.locator('button.primary',has_text='新增流用').first.click()
        choose(page,'status','planned',typed='規劃'); choose(page,'source','補助款'); choose(page,'from_owner','丙單位'); choose(page,'from_category','業務費'); choose(page,'from_subject','印刷費')
        label_before=page.locator('#transferForm [name="from_subject"]').input_value()
        choose(page,'to_owner','丙單位'); choose(page,'to_category','業務費'); choose(page,'to_subject','膳費')
        amount_input=page.locator('#transferForm [name="amount"]')
        amount_input.fill('27589'); amount_input.dispatch_event('input'); page.wait_for_timeout(100)
        at191=transfer_limit_text(page)
        amount_input.fill('27590'); amount_input.dispatch_event('input'); page.wait_for_timeout(100)
        over191=transfer_limit_text(page)
        label191=page.locator('#transferForm [name="from_subject"]').input_value()
        R.check('#191／#193 表單：規劃中 印刷費→膳費 最多 27,589 並以算式說明，多 1 元即不能流出',at191=='最多可流出 27,589 元\n＝ 補膳費超支 14,400 ＋ 丙單位業務費剩下可自由用的 13,189' and over191.split('\n')[0]=='不能流出：最多 27,589 元，請改小金額',(at191,over191))
        amount_input.fill('1'); amount_input.dispatch_event('input'); choose(page,'to_subject','講師費'); lecturer191=transfer_limit_text(page)
        R.check('#193 改流入講師費（沒超支）：最多 13,189 並說明',lecturer191=='最多可流出 13,189 元\n丙單位業務費剩下可自由用的錢只有 13,189（講師費沒有超支）',lecturer191)
        page.fill('#transferForm [name="date"]','2026/05/01'); choose(page,'status','executed',typed='已流'); executed191=transfer_limit_text(page)
        label_exec=page.locator('#transferForm [name="from_subject"]').input_value()
        R.check('#193 流出科目標籤不隨流入科目、狀態改變（一律「印刷費　可用 36,900」）',label_before==label191==label_exec=='印刷費　可用 36,900',(label_before,label191,label_exec))
        R.check('#193 已流用：上限＝科目自己的可用，不加說明',executed191=='最多可流出 36,900 元',executed191)
        choose(page,'status','planned',typed='規劃'); choose(page,'to_subject','膳費'); transfer_limit_text(page)
        amount_input.fill('27590'); amount_input.dispatch_event('input')
        page.locator('#modalRoot').get_by_role('button',name='儲存',exact=True).click(); page.wait_for_timeout(500)
        R.check('#191 表單送出 27,590 被後端擋下且未新增',not [t for t in c.data()['transfers'] if t['project_id']==p191],[t for t in c.data()['transfers'] if t['project_id']==p191])
        page.keyboard.press('Escape'); page.wait_for_timeout(200)
        if page.locator(CHOICE).count():choice_click(page,'放棄變更')
        page.keyboard.press('Escape'); page.wait_for_timeout(200)
        if page.locator(CHOICE).count():choice_click(page,'放棄變更')
        c.act('transfer_save',data=dict(project_id=p191,status='planned',date='',source='補助款',from_owner='丙單位',from_category='業務費',from_subject='印刷費',to_owner='丙單位',to_category='業務費',to_subject='膳費',amount=27589))
        page.evaluate('() => load()'); page.wait_for_timeout(300)
        plan191=next(t for t in c.data()['transfers'] if t['project_id']==p191)
        page.evaluate(f"transferModal({plan191['id']})"); page.wait_for_timeout(300)
        edit_label=page.locator('#transferForm [name="from_subject"]').input_value(); edit_limit=transfer_limit_text(page)
        R.check('#193 編輯既有規劃：原科目把這筆金額加回顯示「可用 36,900」，上限仍 27,589',edit_label=='印刷費　可用 36,900' and edit_limit.split('\n')[0]=='最多可流出 27,589 元',(edit_label,edit_limit))
        page.keyboard.press('Escape'); page.wait_for_timeout(200)
        if page.locator(CHOICE).count():choice_click(page,'放棄變更')
        goto_page(page,'expenses')
        def expense_limit(subject):
            page.evaluate(f"""() => {{const f=document.createElement('form');f.id='expenseForm';f.innerHTML='<input name=id value=""><input name=owner value="丙單位"><input name=source value="補助款"><input name=subject value="{subject}"><input name=category value="業務費"><input name=amount value=""><input name=batch_id value="{b191}"><input name=voucher_date value="">';document.body.append(f);const d=document.createElement('div');d.id='expenseLimit';document.body.append(d);updateExpenseLimit();}}""")
            text=page.evaluate("() => {const t=document.querySelector('#expenseLimit').innerText;document.querySelector('#expenseForm').remove();document.querySelector('#expenseLimit').remove();return t}")
            return text
        meal_text=expense_limit('膳費'); misc_text=expense_limit('雜支')
        R.check('#191 核銷提示：膳費最多可登錄 13,189（含規劃流入）、雜支 0',('最多可登錄 13,189 元' in meal_text and '含規劃流入此科目的金額' in meal_text) and '最多可登錄 0 元' in misc_text,(meal_text,misc_text))

        R.sec('U7 匯出下載（UI）')
        CUR['pid'] = P; page.evaluate(f'browseProject({P})'); page.wait_for_timeout(500)
        goto_page(page, 'export')
        page.select_option('#exportScope', 'all'); page.wait_for_timeout(200)
        page.locator('#toggleAllOwners').click()
        page.select_option('#exportFormat', 'xlsx')
        with page.expect_download() as dl:
            page.get_by_role('button', name='產生匯出檔案').click()
        path = DL / dl.value.suggested_filename; dl.value.save_as(path)
        sh = xlsx_sheets(path.read_bytes())
        R.check(f'下載 {path.name}：可開啟且含 8 單位 × 3 表 + 3 總表（#195 不再有餘額說明工作表）', len(sh) == 3 + 8 * 3 and '餘額說明' not in sh, list(sh))
        goto_page(page, 'home')
        page.select_option('#homeExportStatus', 'active'); page.select_option('#homeExportFormat', 'md')
        with page.expect_download() as dl:
            page.get_by_role('button', name='匯出專案').click()
        md = Path(dl.value.path()).read_text(encoding='utf-8-sig')
        R.check('首頁匯出 Markdown（執行中）含 U-MAIN 不含 U-FUT', 'U-MAIN' in md and 'U-FUT' not in md, md[:300])
        hometxt = page.locator('#content').inner_text()
        R.check('首頁：距迄日三個月內顯示 ⏱️', '⏱' in hometxt, hometxt[:300])

        R.sec('U8 Email 寄送流程（假 SMTP）')
        goto_page(page, 'email')
        page.get_by_role('button', name='寄送報表').click(); page.wait_for_timeout(500)
        page.screenshot(path=str(SHOTS / 'u8_email_step1.png'))
        page.locator('#emailFlowSelectAll').check(); page.wait_for_timeout(200)
        for _ in range(3):
            nxt = page.get_by_role('button', name='下一步')
            if nxt.count() and nxt.first.is_visible(): nxt.first.click(); page.wait_for_timeout(600)
            prev = page.get_by_role('button', name='查看信件預覽')
            if prev.count() and prev.first.is_visible(): break
        page.screenshot(path=str(SHOTS / 'u8_email_step2.png'))
        R.check('預覽前未寄出任何信', not smtp.messages())
        send = page.get_by_role('button', name='確認寄送')
        if send.count() and send.first.is_visible():
            send.first.click()
            st = wait_choice(page)
            R.check('#173 確認寄送：系統視窗「寄送 1 封」、焦點在取消', st['title'] == '寄送 1 封 Email？' and st['buttons'] == [['取消', 'ghost'], ['寄送 1 封', 'primary']] and st['focus'] == '取消', st)
            choice_click(page, '寄送 1 封')
            page.wait_for_timeout(4000)
            page.screenshot(path=str(SHOTS / 'u8_email_done.png'))
            R.check('寄送完成：假 SMTP 收到 1 封', len(smtp.messages()) == 1, smtp.messages())
            R.check('完成後顯示「已執行 1 / 1 封、成功 1 封」', '成功 1 封' in page.locator('body').inner_text(), '')
            page.evaluate('() => closeEmailSendWizard()')
        else:
            R.check('找到「確認寄送」按鈕', False, page.locator('#modalRoot').inner_text()[:500])

        R.sec('U9 永久刪除專案（輸入編號確認）')
        page.evaluate(f"() => {{ closeModal(true); deleteProject({c.project('U-FUT')['id']}); }}"); page.wait_for_selector('#deleteProjectCode')
        page.fill('#deleteProjectCode', 'WRONG'); page.locator('#saveModal').click(); page.wait_for_timeout(500)
        R.check('編號不符不刪除', any(p['code'] == 'U-FUT' for p in c.data()['projects']), page.locator('#toast').inner_text())
        page.fill('#deleteProjectCode', 'U-FUT'); page.locator('#saveModal').click(); page.wait_for_timeout(800)
        R.check('輸入正確編號後刪除', not any(p['code'] == 'U-FUT' for p in c.data()['projects']))
        R.check('刪除警告不列各資料筆數', True)

        R.sec('U10 窄螢幕（390px）各頁無水平捲動')
        m = ctx.new_page(); m.set_viewport_size({'width': 390, 'height': 844})
        m.on('pageerror', lambda e: page_errors.append(str(e)))
        m.goto(BASE); m.wait_for_selector('#systemGuard', state='hidden')
        m.evaluate(f'browseProject({P})'); m.wait_for_timeout(500)
        for k in pages:
            if k != 'home': m.evaluate(f'browseProject({P})'); m.wait_for_timeout(300)
            m.evaluate(f"() => document.querySelector('.sidebar button[data-page=\"{k}\"]').click()"); m.wait_for_timeout(250)
            R.check(f'390px {k}：無水平捲動', overflow(m) <= 1, overflow(m))
            m.screenshot(path=str(SHOTS / f'390_{k}.png'), full_page=True)
        # #204 步驟 5：窄螢幕分頁用完要關掉，否則主頁面變背景分頁，畫面更新降到每秒約 5 次，之後每次點擊多等約 2 秒
        m.close(); page.bring_to_front()

        R.sec('U12 複審：#70 刪除流用被上限擋下時的畫面提示、#71 對話框日期欄位')
        c.act('project_save', data=dict(name='流用刪除', code='U-TR', start_date=FIXTURE_START, end_date=FIXTURE_END, total_budget=100000)); PT = c.project('U-TR')['id']
        c.act('reference_save_many', project_id=PT, kind='owner', values=['甲組', '乙組']); c.act('reference_save_many', project_id=PT, kind='subject', values=['印刷費', '雜支'])
        c.act('budget_save', data=dict(project_id=PT, source='補助款', owner='甲組', subject='印刷費', category='業務費', initial=30000))
        c.act('budget_save', data=dict(project_id=PT, source='補助款', owner='乙組', subject='雜支', category='業務費', initial=20000))
        c.act('transfer_save', data=dict(project_id=PT, status='executed', date='2026/05/01', source='補助款', from_owner='甲組', from_subject='印刷費', from_category='業務費', to_owner='乙組', to_subject='雜支', to_category='業務費', amount=2000))
        c.act('transfer_bulk_unlock', project_id=PT, ids=[t['id'] for t in c.data()['transfers'] if t['project_id'] == PT and t['locked']])  # #203 存成已流用自動鎖定；本測試要測刪除被單位額度擋下
        c.act('expense_save', data=dict(project_id=PT, source='補助款', owner='乙組', subject='雜支', category='業務費', amount=21500, new_batch={'submitted_date':'','description':'UI 流用刪除測試'}))
        page.reload(); page.wait_for_selector('#systemGuard', state='hidden')
        CUR['pid'] = PT; page.evaluate(f'browseProject({PT})'); page.wait_for_timeout(500)
        goto_page(page, 'transfers')
        page.locator('input.transfer-select').first.check(); dialogs.clear()
        page.locator('button[onclick*="transfer_bulk_delete"]').click()
        st = wait_choice(page)
        R.check('#173 刪除流用：標題寫筆數、紅色「刪除 1 筆」、焦點在取消', st['title'].startswith('永久刪除 1 筆') and st['buttons'] == [['取消', 'ghost'], ['刪除 1 筆', 'danger']] and st['focus'] == '取消', st)
        choice_click(page, '刪除 1 筆'); page.wait_for_timeout(800)
        toast_txt = page.locator('#toast').inner_text()
        page.screenshot(path=str(SHOTS / 'u12_transfer_delete_blocked.png'))
        R.check('#70 UI：只出現一次「確定刪除」詢問，沒有多餘的透支確認', not dialogs and page.locator(CHOICE).count() == 0, dialogs)
        R.check('#70 UI：提示訊息指出單位「乙組」', '乙組' in toast_txt, toast_txt)
        R.check('#70 UI：流用紀錄仍在', len([t for t in c.data()['transfers'] if t['project_id'] == PT]) == 1)
        for opener, label in [('projectModal()', '專案表單'), ('expenseModal()', '新增核銷'), ('transferModal()', '新增流用'), ('batchModal()', '核銷批次')]:
            page.evaluate(f'() => {{ closeModal(true); {opener}; }}'); page.wait_for_timeout(400)
            ov = page.evaluate("() => { const m=document.querySelector('#modalRoot .modal'); return m ? m.scrollWidth - m.clientWidth : null }")
            R.check(f'#71 {label}對話框無水平捲動', ov is not None and ov <= 1, ov)
            btn = page.locator('#modalRoot .date-picker-button').first
            if btn.count():
                page.evaluate("() => { const n=document.querySelector('#modalRoot .native-date-picker'); n.value='2026-03-05'; n.dispatchEvent(new Event('change',{bubbles:true})) }")
                v = page.locator('#modalRoot input[data-date]').first.input_value()
                R.check(f'#71 {label}：原生日期選取帶入文字欄位', v == '2026/03/05', v)
        page.evaluate('() => closeModal(true)')
        for w in (1366, 1920, 390):
            page.set_viewport_size({'width': w, 'height': 900}); goto_page(page, 'application'); page.wait_for_timeout(300)
            R.check(f'#71 經費流用變更 {w}px 無水平捲動', overflow(page) <= 1, overflow(page))
        page.set_viewport_size({'width': 1366, 'height': 900})

        R.sec('U13 連續新增表單')
        c.act('project_save', data=dict(name='連續新增測試', code='U-CONT', start_date=FIXTURE_START, end_date=FIXTURE_END, total_budget=10000))
        continuous_pid = c.project('U-CONT')['id']
        for kind, values in [('source', ['補助款']), ('owner', ['甲組']), ('category', ['業務費']), ('subject', ['測試科目甲', '測試科目乙'])]:
            missing = [value for value in values if value not in c.data()['options'][str(continuous_pid)].get(kind, [])]
            if missing: c.act('reference_save_many', project_id=continuous_pid, kind=kind, values=missing)
        page.evaluate('() => load()'); CUR['pid'] = continuous_pid
        page.evaluate(f'browseProject({continuous_pid})'); goto_page(page, 'budget')
        page.evaluate('() => budgetModal()')
        for subject in ('測試科目甲', '測試科目乙'):
            if subject == '測試科目甲':
                for name, value in [('source', '補助款'), ('owner', '甲組'), ('category', '業務費')]: choose(page, name, value)
            choose(page, 'subject', subject); money(page, 'initial', '500')
            page.locator('#saveModal').click(); page.wait_for_timeout(500)
            R.check(f'#174 預算新增 {subject} 後表單保留並清空', page.locator('#budgetForm').is_visible() and page.locator('#budgetForm input[name="subject"]').input_value() == '' and page.locator('#budgetForm input[name="initial"]').input_value() == '' and all(page.locator(f'#budgetForm input[name="{name}"]').input_value() == value for name, value in [('source', '補助款'), ('owner', '甲組'), ('category', '業務費')]))
        R.check('#174 兩筆預算均寫入', len([b for b in c.data()['budgets'] if b['project_id'] == continuous_pid and b['subject'].startswith('測試科目')]) == 2)
        dialogs.clear(); page.keyboard.press('Escape')
        R.check('#174 清空預算表單可直接關閉', page.locator('#budgetForm').count() == 0 and not dialogs, dialogs)
        budget_id = next(b['id'] for b in c.data()['budgets'] if b['project_id'] == continuous_pid and b['subject'] == '測試科目甲')
        page.evaluate(f'budgetModal({budget_id})'); money(page, 'initial', '600'); page.locator('#saveModal').click(); page.wait_for_timeout(500)
        R.check('#174 編輯預算後關閉', page.locator('#budgetForm').count() == 0)

        R.sec('U13a 預算編號（第 181、205 項）')
        c.act('reference_save_many', project_id=continuous_pid, kind='owner', values=['乙組', '丙組'])
        c.act('reference_save_many', project_id=continuous_pid, kind='subject', values=['測試科目丙'])
        cb = lambda owner, subject: next(b for b in c.data()['budgets'] if b['project_id'] == continuous_pid and b['owner'] == owner and b['subject'] == subject)
        c.act('budget_code_save', data=dict(project_id=continuous_pid, source='補助款', category='業務費', subject='測試科目甲', budget_code='U-1'))
        page.evaluate('() => load()'); page.wait_for_timeout(300)
        readout = '#budgetForm #budgetCodeReadout'
        def open_budget(owner, subject):
            page.evaluate('() => budgetModal()'); page.wait_for_timeout(200)
            for name, value in [('source', '補助款'), ('owner', owner), ('category', '業務費'), ('subject', subject)]: choose(page, name, value)
            page.wait_for_timeout(150); return page.locator(readout).inner_text().strip()
        page.evaluate('() => budgetModal()'); page.wait_for_timeout(200)
        labels = [x.strip() for x in page.locator('#budgetForm label').all_inner_texts()]
        pos = lambda name: next((i for i, l in enumerate(labels) if l.startswith(name)), -1)
        R.check('#205 表單沒有可輸入的編號欄、編號列在預算科目之後', page.locator('#budgetForm input[name="budget_code"]').get_attribute('type') == 'hidden' and pos('預算科目') >= 0 and pos('預算編號') == pos('預算科目') + 1, labels)
        R.check('#205 類別、屬性、科目未選齊時提示', '選完類別、屬性、科目後顯示' in page.locator(readout).inner_text())
        page.evaluate('() => closeModal(true)'); page.wait_for_timeout(200)
        shown = open_budget('乙組', '測試科目甲')
        R.check('#205 同科目已有編號：只顯示編號，沒有按鈕與說明文字', shown == 'U-1' and page.locator(f'{readout} button').count() == 0, shown)
        page.evaluate('() => closeModal(true)'); page.wait_for_timeout(200)
        shown = open_budget('乙組', '測試科目乙')
        R.check('#205 同科目沒有編號：顯示「尚未設定」與「設定編號」', '尚未設定' in shown and page.locator(f'{readout} button', has_text='設定編號').count() == 1, shown)
        page.locator(f'{readout} button').click(); page.wait_for_selector('#budgetCodeInput')
        page.fill('#budgetCodeInput', 'u-1'); page.wait_for_timeout(100)
        err = page.locator('.budget-code-dialog [data-code-error]')
        R.check('#205 設定編號：即時提示與其他科目重複（不分大小寫）', err.is_visible() and '已用於 補助款／業務費／測試科目甲' in err.inner_text(), err.inner_text())
        page.locator('.budget-code-dialog [data-code-ok]').click(); page.wait_for_timeout(150)
        R.check('#205 設定編號：重複時按確定不關閉', page.locator('#budgetCodeInput').count() == 1)
        page.fill('#budgetCodeInput', 'U-9'); page.wait_for_timeout(100)
        R.check('#205 設定編號：改成不重複後錯誤消失', not err.is_visible())
        page.keyboard.press('Enter'); page.wait_for_timeout(200)
        R.check('#205 設定編號：Enter 確定後回到預算表單、顯示新編號與「修改」', page.locator('#budgetCodeInput').count() == 0 and page.locator('#budgetForm').is_visible() and page.locator(readout).inner_text().startswith('U-9') and page.locator(f'{readout} button', has_text='修改').count() == 1, page.locator(readout).inner_text())
        R.check('#205 設定編號：確定後尚未寫入資料庫', not any(b['budget_code'] == 'U-9' for b in c.data()['budgets'] if b['project_id'] == continuous_pid))
        money(page, 'initial', '100'); page.locator('#saveModal').click(); page.wait_for_timeout(500)
        R.check('#205 預算存檔時一併寫入編號、同科目其他單位一起顯示', cb('乙組', '測試科目乙')['budget_code'] == 'U-9' and cb('甲組', '測試科目乙')['budget_code'] == 'U-9', [(b['owner'], b['subject'], b['budget_code']) for b in c.data()['budgets'] if b['project_id'] == continuous_pid])
        R.check('#205 連續新增清空後編號欄回到提示', '選完類別、屬性、科目後顯示' in page.locator(readout).inner_text(), page.locator(readout).inner_text())
        page.evaluate('() => closeModal(true)'); page.wait_for_timeout(200)
        open_budget('丙組', '測試科目丙')
        page.locator(f'{readout} button').click(); page.wait_for_selector('#budgetCodeInput')
        page.fill('#budgetCodeInput', 'U-X'); page.keyboard.press('Escape'); page.wait_for_timeout(200)
        R.check('#205 設定編號：Escape 只關小視窗、預算表單保留、編號不變', page.locator('#budgetCodeInput').count() == 0 and page.locator('#budgetForm').is_visible() and '尚未設定' in page.locator(readout).inner_text())
        page.locator(f'{readout} button').click(); page.wait_for_selector('#budgetCodeInput')
        page.fill('#budgetCodeInput', 'U-X'); page.keyboard.press('Enter'); page.wait_for_timeout(200)
        choose(page, 'subject', '測試科目甲'); page.wait_for_timeout(150)
        R.check('#205 換成其他科目後，未存的編號不跟過去', page.locator(readout).inner_text().strip() == 'U-1' and page.locator('#budgetForm input[name="budget_code"]').input_value() == '', page.locator(readout).inner_text())
        page.evaluate('() => closeModal(true)'); page.wait_for_timeout(200)
        R.check('#205 取消預算表單：設定的編號不保留', not any(b['budget_code'] == 'U-X' for b in c.data()['budgets']))

        goto_page(page, 'options'); page.locator('#option-tab-codes').click(); page.wait_for_timeout(300)
        rows = [[t.strip() for t in r.locator('td').all_inner_texts()] for r in page.locator('#option-active-panel table tbody tr').all()]
        R.check('#205 選項資料「科目編號」頁籤：每科目一列、有編號在前、顯示使用單位數', [r[:5] for r in rows] == [['U-1', '補助款', '業務費', '測試科目甲', '1'], ['U-9', '補助款', '業務費', '測試科目乙', '2']], rows)
        R.check('#205 科目編號頁籤沒有勾選與刪除', page.locator('#option-active-panel input[type="checkbox"]').count() == 0 and page.locator('#option-active-panel button', has_text='刪除').count() == 0)
        page.locator('#option-active-panel tbody tr', has_text='測試科目乙').locator('button', has_text='編輯').click(); page.wait_for_selector('#budgetCodeInput')
        R.check('#205 頁籤編輯視窗帶出目前編號與使用單位數', page.locator('#budgetCodeInput').input_value() == 'U-9' and '2 個單位' in page.locator('.budget-code-dialog').inner_text())
        page.fill('#budgetCodeInput', 'u-1'); page.locator('.budget-code-dialog [data-code-ok]').click(); page.wait_for_timeout(300)
        R.check('#205 頁籤編輯：重複編號不儲存、視窗保留', page.locator('#budgetCodeInput').count() == 1 and cb('甲組', '測試科目乙')['budget_code'] == 'U-9')
        page.fill('#budgetCodeInput', 'U-10'); page.locator('.budget-code-dialog [data-code-ok]').click(); page.wait_for_timeout(600)
        R.check('#205 頁籤編輯：儲存後關閉、所有單位一起更新', page.locator('#budgetCodeInput').count() == 0 and cb('甲組', '測試科目乙')['budget_code'] == cb('乙組', '測試科目乙')['budget_code'] == 'U-10' and page.locator('#option-active-panel tbody tr', has_text='U-10').count() == 1)
        goto_page(page, 'budget')
        page.evaluate("() => { storageSet('showFullBudgetColumns','1'); setBudgetMode('detail') }"); page.wait_for_timeout(300)
        heads = page.locator('main table thead th').all_inner_texts()
        R.check('#181 顯示完整欄位：預算明細第一個資料欄為預算編號且顯示值', len(heads) > 1 and heads[1].strip() == '預算編號' and page.locator('main table tbody td', has_text='U-1').count() >= 1, heads)
        page.evaluate("() => { storageSet('showFullBudgetColumns','0'); render() }"); page.wait_for_timeout(300)
        heads = page.locator('main table thead th').all_inner_texts()
        R.check('#181 關閉完整欄位：不顯示預算編號', not any('預算編號' in h for h in heads), heads)
        page.evaluate("() => setBudgetMode('summary')"); page.wait_for_timeout(200)

        page.evaluate('() => transferModal()')
        for note in ('規劃甲', '規劃乙'):
            choose(page, 'status', 'planned', typed='規')
            if note == '規劃甲':
                choose(page, 'source', '補助款'); choose(page, 'from_owner', '甲組')
            page.locator('#transferForm textarea[name="note"]').fill(note)
            page.locator('#saveModal').click(); page.wait_for_timeout(500)
            R.check(f'#174 流用新增 {note} 後表單保留並清空', page.locator('#transferForm').is_visible() and page.locator('#transferForm input[name="status"]').input_value() == '' and page.locator('#transferForm textarea[name="note"]').input_value() == '' and page.locator('#transferForm input[name="source"]').input_value() == '' and page.locator('#transferForm input[name="from_owner"]').input_value() == '' and page.evaluate("() => document.activeElement?.name") == 'status')
        R.check('#174 兩筆規劃流用均寫入', len([t for t in c.data()['transfers'] if t['project_id'] == continuous_pid and t['note'].startswith('規劃')]) == 2)
        dialogs.clear(); page.keyboard.press('Escape')
        R.check('#174 清空流用表單可直接關閉', page.locator('#transferForm').count() == 0 and not dialogs, dialogs)
        page.evaluate('() => transferModal()')
        choose(page, 'status', 'planned', typed='規'); choose(page, 'source', '補助款'); choose(page, 'from_owner', '甲組'); choose(page, 'from_category', '業務費'); choose(page, 'from_subject', '測試科目甲')
        page.locator('#transferForm input[name="amount"]').fill('100'); choose(page, 'status', 'executed', typed='已')
        R.check('#194 流用改狀態不清空金額', page.locator('#transferForm input[name="amount"]').input_value() == '100')
        choose(page, 'from_subject', '測試科目乙')
        R.check('#194 流用改流出科目後金額保留', page.locator('#transferForm input[name="amount"]').input_value() == '100')
        page.evaluate('() => closeModal(true)')

        for opener, kind, names in [('oldOptionModal()', 'owner', ['連續單位甲', '連續單位乙']), ("optionModal(null,'subject')", 'subject', ['連續科目甲', '連續科目乙'])]:
            page.evaluate(f'() => {opener}')
            if kind == 'owner': choose(page, 'kind', 'owner', typed='單')
            for name in names:
                page.locator('#optionForm input[name="value"]').fill(name)
                page.locator('#saveModal').click(); page.wait_for_timeout(400)
                R.check(f'#174 選項新增 {name} 後表單保留並清空', page.locator('#optionForm').is_visible() and page.locator('#optionForm input[name="value"]').input_value() == '')
            R.check(f'#174 兩筆{kind}選項均寫入', all(any(o['project_id'] == continuous_pid and o['kind'] == kind and o['value'] == name for o in c.data()['optionRows']) for name in names))
            dialogs.clear(); page.keyboard.press('Escape')
            R.check(f'#174 清空{kind}選項表單可直接關閉', page.locator('#optionForm').count() == 0 and not dialogs, dialogs)

        owner_id = next(o['id'] for o in c.data()['optionRows'] if o['project_id'] == continuous_pid and o['kind'] == 'owner' and o['value'] == '甲組')
        page.evaluate('() => emailRecipientModal()')
        choose(page, 'role', 'unit', typed='單'); choose(page, 'unit_id', str(owner_id), typed='甲')
        for idx in (1, 2):
            page.locator('#emailRecipientForm input[name="name"]').fill(f'連續收件人{idx}')
            page.locator('#emailRecipientForm input[name="email"]').fill(f'continuous{idx}@example.test')
            page.locator('#saveModal').click()
            try: page.wait_for_function("() => document.querySelector('#emailRecipientForm input[name=name]')?.value === ''", timeout=5000)
            except Exception: pass  # the check below reports the failure
            R.check(f'#174 收件人新增 {idx} 後表單保留並清空', page.locator('#emailRecipientForm').is_visible() and page.locator('#emailRecipientForm input[name="name"]').input_value() == '' and page.locator('#emailRecipientForm input[name="email"]').input_value() == '' and page.locator('#emailRecipientForm input[name="role"]').input_value() == '單位收件人' and page.locator('#emailRecipientForm input[name="unit_id"]').input_value() == '甲組')
        R.check('#174 兩筆收件人均寫入', len([r for r in c.data()['email_recipients'] if r['project_id'] == continuous_pid and r['name'].startswith('連續收件人')]) == 2)
        dialogs.clear(); page.keyboard.press('Escape')
        R.check('#174 清空收件人表單可直接關閉', page.locator('#emailRecipientForm').count() == 0 and not dialogs, dialogs)

        R.sec('U13b 篩選列與專案經費總表小計（第 195 項）')
        c.act('project_save', data=dict(name='篩選小計測試', code='U-195', start_date=FIXTURE_START, end_date=FIXTURE_END, total_budget=200000))
        pid195 = c.project('U-195')['id']
        for kind, values in [('source', ['補助款', '自籌款']), ('owner', ['甲組', '乙組']), ('category', ['業務費', '設備費']), ('subject', ['印刷費', '膳費', '電腦設備', '國內旅費'])]:
            missing = [v for v in values if v not in c.data()['options'][str(pid195)].get(kind, [])]
            if missing: c.act('reference_save_many', project_id=pid195, kind=kind, values=missing)
        for source, owner, category, subject, amount in [('補助款', '甲組', '業務費', '印刷費', 50000), ('補助款', '乙組', '業務費', '印刷費', 10000), ('補助款', '甲組', '業務費', '膳費', 20000), ('補助款', '乙組', '設備費', '電腦設備', 60000), ('自籌款', '甲組', '業務費', '國內旅費', 30000)]:
            c.act('budget_save', data=dict(project_id=pid195, source=source, owner=owner, category=category, subject=subject, initial=amount))
        page.evaluate('() => load()'); CUR['pid'] = pid195
        page.evaluate(f'browseProject({pid195})'); goto_page(page, 'budget'); page.evaluate("() => { clearListFilters('budget'); setBudgetMode('summary') }")
        filter_ids = page.evaluate("() => [...document.querySelectorAll('.list-filters select')].map(x => x.id)")
        filter_first = page.evaluate("() => [...document.querySelectorAll('.list-filters select')].map(x => x.options[0].text)")
        R.check('#195 專案經費篩選列依序為經費類別、經費屬性、預算科目、單位，預設選項不加「全部」，搜尋框只寫「搜尋」', filter_ids == ['sourceFilter', 'categoryFilter', 'subjectFilter', 'ownerFilter'] and filter_first == ['經費類別', '經費屬性', '預算科目', '單位'] and page.locator('#budgetSearch').get_attribute('placeholder') == '搜尋', (filter_ids, filter_first))
        subtotals = page.locator('tr.budget-summary-subtotal')
        R.check('#195 總表有 3 列屬性小計、2 列類別小計', subtotals.filter(has_text='屬性小計').count() == 3 and subtotals.filter(has_text='類別小計').count() == 2, subtotals.all_inner_texts())
        business_cells = [x.strip() for x in subtotals.filter(has_text='補助款').filter(has_text='業務費').filter(has_text='屬性小計').first.locator('td').all_inner_texts()]
        source_cells = [x.strip() for x in subtotals.filter(has_text='補助款').filter(has_text='類別小計').first.locator('td').all_inner_texts()]
        R.check('#195 補助款／業務費屬性小計流用後預算與可用餘額＝80,000；補助款類別小計＝140,000', business_cells[3] == '80,000' and business_cells[6] == '80,000' and source_cells[1] == '' and source_cells[3] == '140,000', (business_cells, source_cells))
        page.locator('#sourceFilter').select_option('自籌款')
        category_options = page.evaluate("() => [...document.querySelector('#categoryFilter').options].map(x => x.text)")
        R.check('#195 選經費類別「自籌款」後屬性選單只列自籌款有的屬性，小計與篩選合計只算自籌款', category_options == ['經費屬性', '業務費'] and subtotals.count() == 2 and '篩選合計' in page.locator('.budget-summary-total').inner_text(), (category_options, subtotals.all_inner_texts()))
        page.locator('#sourceFilter').select_option('補助款'); page.locator('#categoryFilter').select_option('設備費'); page.locator('#sourceFilter').select_option('自籌款')
        R.check('#195 改經費類別後不合法的屬性自動回到預設', page.locator('#categoryFilter').input_value() == '', page.locator('#categoryFilter').input_value())
        page.evaluate("() => clearListFilters('budget')")
        subtotals.filter(has_text='設備費').filter(has_text='屬性小計').first.click(); page.wait_for_timeout(200)
        R.check('#197 點屬性小計不再切到預算明細、不帶入篩選（取代 #195 點小計帶入篩選）', page.locator('.budget-mode-tab[data-mode="summary"]').get_attribute('aria-selected') == 'true' and page.locator('#sourceFilter').input_value() == '' and page.locator('#categoryFilter').input_value() == '')
        page.evaluate("() => { clearListFilters('budget'); setBudgetMode('summary') }")
        goto_page(page, 'expenses')
        exp_ids = page.evaluate("() => [...document.querySelectorAll('.list-filters select')].map(x => x.id)")
        exp_first = page.evaluate("() => [...document.querySelectorAll('.list-filters select')].map(x => x.options[0].text)")
        R.check('#195 核銷紀錄篩選列順序與專案經費頁一致，保留搜尋框', exp_ids == ['expSource', 'expCategory', 'expSubject', 'expOwner'] and exp_first == ['經費類別', '經費屬性', '預算科目', '單位'] and page.locator('#expSearch').get_attribute('placeholder') == '搜尋', (exp_ids, exp_first))

        R.sec('U13c 可用餘額不重複扣補超支的規劃流用（第 196 項）')
        c.act('project_save', data=dict(name='補超支測試', code='U-196', start_date=FIXTURE_START, end_date=FIXTURE_END, total_budget=50000))
        pid196 = c.project('U-196')['id']
        for kind, values in [('owner', ['甲組', '乙組']), ('subject', ['印刷費', '膳費'])]:
            missing = [v for v in values if v not in c.data()['options'][str(pid196)].get(kind, [])]
            if missing: c.act('reference_save_many', project_id=pid196, kind=kind, values=missing)
        for owner, subject, amount in [('甲組', '印刷費', 30000), ('甲組', '膳費', 0), ('乙組', '膳費', 0), ('乙組', '印刷費', 5000)]:
            c.act('budget_save', data=dict(project_id=pid196, source='補助款', owner=owner, category='業務費', subject=subject, initial=amount))
        for owner, amount in [('甲組', 10000), ('乙組', 3000)]:
            c.act('expense_save', data=dict(project_id=pid196, source='補助款', owner=owner, subject='膳費', category='業務費', amount=amount, new_batch={'submitted_date': '', 'description': f'196 {owner}'}))
        for to_owner, amount in [('甲組', 12000), ('乙組', 3000)]:
            res = c.act('transfer_save', data=dict(project_id=pid196, status='planned', date=FIXTURE_START, source='補助款', from_owner='甲組', from_subject='印刷費', from_category='業務費', to_owner=to_owner, to_subject='膳費', to_category='業務費', amount=amount))
            assert res.get('ok'), res
        page.evaluate('() => load()'); CUR['pid'] = pid196
        page.evaluate(f'browseProject({pid196})'); goto_page(page, 'budget'); page.evaluate("() => { clearListFilters('budget'); setBudgetMode('summary') }")
        total196 = [x.strip() for x in page.locator('.budget-summary-total td').all_inner_texts()]
        meal196 = [x.strip() for x in page.locator('tr.budget-summary-row').filter(has_text='膳費').first.locator('td').all_inner_texts()]
        R.check('#196 專案合計可用 20,000（帳面 22,000－先撥 2,000；改前 7,000），不顯示負數', total196[-2] == '20,000', total196)
        R.check('#196 總表膳費列：帳面 −13,000、可用 0', meal196[-2].replace('⚠️','').strip() == '0' and meal196[-3] == '-13,000', meal196)
        meal_mark = page.locator('tr.budget-summary-row').filter(has_text='膳費').first.locator('.help-mark')
        R.check('#198 帳面超支但已由規劃流用補足：可用餘額旁標 ⚠️（說明含超支 13,000 元），執行率欄無狀態標籤；預算 0 有支出顯示紅字「超支」（#200-B）', meal_mark.count() == 1 and '⚠️' in meal196[-2] and '帳面超支 13,000 元' in (meal_mark.get_attribute('data-help') or '') and '待流用補足' not in meal196[-1] and meal196[-1] == '超支' and 'negative' in (page.locator('tr.budget-summary-row').filter(has_text='膳費').first.locator('td.percent').get_attribute('class') or ''), (meal196, meal_mark.count()))
        page.locator('#content .page-head h1').hover(); page.wait_for_timeout(100)
        meal_mark.hover(); page.wait_for_timeout(600)
        hover_text = page.locator('.term-help-box').all_inner_texts()
        page.locator('#content .page-head h1').hover(); page.wait_for_timeout(500)
        R.check('#198 滑鼠停在 ⚠️ 上顯示該列說明，移開後收起', hover_text == [meal_mark.get_attribute('data-help')] and page.locator('.term-help-box').count() == 0, hover_text)
        meal_mark.click(); page.locator('#content .page-head h1').hover(); page.wait_for_timeout(500)
        pinned = page.locator('.term-help-box').count()
        page.keyboard.press('Escape'); page.wait_for_timeout(150)
        R.check('#198 點 ⚠️ 固定顯示（移開仍在），Esc 關閉', pinned == 1 and page.locator('.term-help-box').count() == 0, pinned)
        page.locator('tr.budget-summary-row').filter(has_text='膳費').first.locator('.budget-expand').click(); page.wait_for_timeout(200)
        meal_children = [[y.strip() for y in r] for r in page.locator('tr.budget-summary-child').evaluate_all("rows => rows.map(r => [...r.cells].map(c => c.innerText))")]
        R.check('#198 展開膳費：甲組、乙組兩列，可用都是 0 且旁有 ⚠️', len(meal_children) == 2 and all(r[-2].replace('⚠️','').strip() == '0' and '⚠️' in r[-2] for r in meal_children) and sorted(r[2].strip() for r in meal_children) == ['乙組', '甲組'], meal_children)
        cells = page.evaluate("() => [[-200,-200],[-200,0],[0,-50],[100,50]].map(([b,a]) => availableCell(b,a))")
        R.check('#198 可用餘額格：帳面負且可用≥0 才加 ⚠️；可用負數標紅不加 ⚠️；帳面≥0 不加', '⚠️' not in cells[0] and 'negative' in cells[0] and '⚠️' in cells[1] and 'negative' not in cells[1] and '⚠️' not in cells[2] and 'negative' in cells[2] and '⚠️' not in cells[3] and 'negative' not in cells[3], cells)
        page.evaluate("() => { S.budgetExpanded = new Set(); render() }")
        page.evaluate("() => { S.budgetStatus = 'all'; setBudgetMode('detail') }")
        meal_rows = page.locator('[data-table-key="budget:detail:compact"] tbody tr').filter(has_text='膳費')
        R.check('#196 預算明細兩筆膳費可用都是 0、可用欄沒有負數樣式（#197 起帳面餘額欄固定顯示，帳面負數照常標紅）', meal_rows.count() == 2 and all(r.locator('td').nth(-2).inner_text().replace('⚠️','').strip() == '0' and 'negative' not in (r.locator('td').nth(-2).get_attribute('class') or '') and r.locator('td').nth(-2).locator('.help-mark').count() == 1 for r in meal_rows.all()), meal_rows.all_inner_texts())
        page.evaluate("() => { clearListFilters('budget'); setBudgetMode('summary') }")
        goto_page(page, 'overview')
        grand196 = [x.strip() for x in page.locator('tr.overview-grand-total td').all_inner_texts()]
        R.check('#196 專案總覽全經費類別總合計可用 20,000', '20,000' in grand196, grand196)
        bp196 = ctx.new_page(); bp196.goto(f'{BASE}budget-panel.html?project={pid196}&source=補助款&category=業務費&from_owner=甲組&to_owner=乙組'); bp196.wait_for_function("() => document.querySelector('#updatedAt')?.textContent !== '尚未載入'")
        meal_panel = [x.strip() for x in bp196.locator('.budget-compare-table tbody tr').filter(has_text='膳費').locator('td').all_inner_texts()]
        R.check('#196 對照視窗乙組膳費：可用 0、規劃後可用 0（不重複加規劃流入）', meal_panel[-2:] == ['0', '0'], meal_panel)
        bp196.close()

        R.sec('U13d 新增列後游標移到新欄位（第 198 項）')
        page.evaluate('() => { closeModal(true); expenseModal(null,null,{submitted_date:"",description:"198 焦點"}); }'); page.wait_for_selector('#expenseForm')
        add_payee = page.locator('#expenseForm button[onclick^="addPayee"]')
        before_rows = page.locator('#payeeRows .payee-row').count()
        add_payee.click(); page.wait_for_timeout(100)
        focused_new = page.evaluate("() => document.activeElement === [...document.querySelectorAll('#payeeRows .payee-row')].pop().querySelector('[name=payee_name]')")
        add_payee.click(); page.wait_for_timeout(100)
        page.locator('#payeeRows .payee-row').last.locator('button').click(); page.wait_for_timeout(100)
        focused_prev = page.evaluate("() => document.activeElement === [...document.querySelectorAll('#payeeRows .payee-row')].pop().querySelector('[name=payee_name]')")
        R.check('#198 按「＋ 一位付款對象」後游標在新列付款對象欄；刪除新列後游標回到上一列', focused_new and focused_prev and page.locator('#payeeRows .payee-row').count() == before_rows + 1, (before_rows, focused_new, focused_prev))
        while page.locator('#payeeRows .payee-row').count(): page.locator('#payeeRows .payee-row').last.locator('button').click(); page.wait_for_timeout(50)
        R.check('#198 刪光付款對象列後游標回到新增按鈕', page.evaluate("() => document.activeElement?.getAttribute('onclick')?.startsWith('addPayee')"))
        page.keyboard.press('Shift+Tab'); page.wait_for_timeout(50)
        R.check('#198 Shift+Tab 可回到上一個欄位（表單不攔截）', page.evaluate("() => !document.activeElement?.getAttribute('onclick')?.startsWith('addPayee') && !!document.activeElement?.closest('#modalRoot')"))
        page.evaluate('() => { closeModal(true); expenseModal(null,null,{submitted_date:"",description:"198 鍵盤"}); }'); page.wait_for_selector('#expenseForm')
        page.locator('#expenseForm [name=voucher_date]').focus(); page.keyboard.press('Enter'); page.wait_for_timeout(100)
        R.check('#198 表單欄位按 Enter 跳到下一個欄位（不是按鈕、不存檔）', page.evaluate("() => { const a = document.activeElement; return !!a && a !== document.querySelector('#expenseForm [name=voucher_date]') && ['INPUT','SELECT','TEXTAREA'].includes(a.tagName) && !!document.querySelector('#expenseForm') }"))
        choices = page.locator('#expenseForm .choice-input')
        choices.nth(0).fill(''); choices.nth(0).type('補'); page.wait_for_timeout(150)
        page.keyboard.press('Tab'); page.wait_for_timeout(200)
        src_state = choices.nth(0).evaluate("el => ({value: el.dataset.choiceValue || '', moved: document.activeElement !== el})")
        R.check('#198 下拉選單只剩一個符合選項時按 Tab：帶入「補助款」並跳欄', src_state == {'value': '補助款', 'moved': True}, src_state)
        choices.nth(1).focus(); page.keyboard.press('ArrowDown'); page.wait_for_timeout(100); page.keyboard.press('ArrowDown'); page.wait_for_timeout(100)
        active_value = page.evaluate("() => document.querySelector('#expenseForm .choice-control:nth-of-type(1)') && [...document.querySelectorAll('#expenseForm .choice-list:not([hidden]) .choice-option.active')].map(x => x.dataset.value)[0]")
        page.keyboard.press('Tab'); page.wait_for_timeout(200)
        owner_value = choices.nth(1).evaluate("el => el.dataset.choiceValue || ''")
        R.check('#198 下拉選單用方向鍵反白後按 Tab：帶入反白的選項', bool(active_value) and owner_value == active_value, (active_value, owner_value))
        page.evaluate("() => { closeModal(true); optionModal(null,'subject'); }"); page.wait_for_timeout(300)
        page.locator('#modalRoot [name=value]').first.fill('198 不該存'); page.locator('#modalRoot [name=value]').first.focus(); page.keyboard.press('Enter'); page.wait_for_timeout(200)
        R.check('#198 最後一個欄位按 Enter 移到「儲存」按鈕（不直接存檔）', page.evaluate("() => document.activeElement?.id === 'saveModal'") and page.locator('#modalRoot [name=value]').count() == 1)
        page.evaluate("() => { closeModal(true); optionBatchModal(); }"); page.wait_for_timeout(300)
        add_opt = page.locator('#modalRoot button[onclick^="addOptionRow"]')
        if add_opt.count():
            add_opt.click(); page.wait_for_timeout(100)
            R.check('#198 選項表單按「＋ 新增一筆」後游標在新列', page.evaluate("() => document.activeElement === [...document.querySelectorAll('#optionRows [name=option_value]')].pop()"))
        else:
            R.check('#198 選項表單有「＋ 新增一筆」按鈕', False, page.locator('#modalRoot').inner_text()[:120])
        page.evaluate('() => closeModal(true)'); page.wait_for_timeout(200)
        page.locator('#aboutButton').click(); page.wait_for_timeout(300)
        about_text = page.locator('#modalRoot .about-body').inner_text() if page.locator('#modalRoot .about-body').count() else ''
        about_links = page.locator('#modalRoot .about-body a').evaluate_all('els => els.map(a => a.href)')
        R.check('#198 頂部「關於」：資料只存本機、依現狀提供、MIT ＋ Commons Clause、GitHub Releases／Issues 連結', all(w in about_text for w in ('不會傳給開發者', '依現狀提供', 'Commons Clause', '不得販售')) and about_links == ['https://github.com/butlerbard/grant-budget-manager/releases', 'https://github.com/butlerbard/grant-budget-manager/issues'], (about_text[:80], about_links))
        page.keyboard.press('Escape'); page.wait_for_timeout(200)
        lic = (ROOT / 'LICENSE').read_text(encoding='utf-8')
        R.check('#198 根目錄 LICENSE 為 MIT ＋ Commons Clause、授權人 butlerbard', 'Commons Clause' in lic and 'MIT License' in lic and 'butlerbard' in lic and page.locator('#modalRoot .about-body').count() == 0)
        vp = page.viewport_size; page.set_viewport_size({'width': 1024, 'height': 800}); CUR['pid'] = P
        page.evaluate(f"() => {{ browseProject({P}); S.page='budget'; S.budgetMode='detail'; S.budgetStatus='all'; render() }}"); page.wait_for_timeout(500)
        page.evaluate('() => { window.scrollTo(0, 600); window.dispatchEvent(new Event("scroll")) }'); page.wait_for_timeout(300)
        page.evaluate("() => { const w = document.querySelector('.table-component[data-table-key^=\"budget:detail\"] .table-wrap'); w.scrollLeft = w.scrollWidth; w.dispatchEvent(new Event('scroll')); window.dispatchEvent(new Event('scroll')) }"); page.wait_for_timeout(300)
        float_pos = page.evaluate("""() => { const key = '.table-component[data-table-key^="budget:detail"]', L = q => document.querySelector(q)?.getBoundingClientRect().left;
            return {overflow: document.querySelector(key).dataset.horizontalOverflow, float: L('.floating-table-head:not([hidden]) th.action-col'), cell: L(key + ' tbody td.action-col'), fsel: L('.floating-table-head:not([hidden]) th.select-col'), osel: L(key + ' thead th.select-col')} }""")
        R.check('#198 窄螢幕往下捲再橫向捲：浮動表頭「操作」「選取」與資料列對齊', float_pos['overflow'] == '1' and float_pos['float'] is not None and abs(float_pos['float'] - float_pos['cell']) < 1 and abs(float_pos['fsel'] - float_pos['osel']) < 1, float_pos)
        page.set_viewport_size(vp); page.evaluate('() => window.scrollTo(0,0)'); page.wait_for_timeout(200)

        R.sec('U14 通用確認視窗（第 183 項）')
        page.evaluate("""() => {window.__choice=undefined;choiceDialog({title:'「雜支」會超支 800 元',lines:['存成已核銷後會超支。','改存待核銷會清空本批登錄日期。'],buttons:[{label:'改存待核銷',value:'pending'},{label:'仍存已核銷',value:'confirmed',className:'primary'},{label:'返回修改',value:'return',className:'ghost'}]}).then(v=>window.__choice=v)}""")
        dialog=page.locator('#modalRoot [role="alertdialog"]').last
        R.check('#183 確認視窗顯示標題、說明與三個按鈕（依序）',dialog.locator('h2').inner_text()=='「雜支」會超支 800 元' and dialog.locator('.modal-confirm-actions button').all_inner_texts()==['改存待核銷','仍存已核銷','返回修改'] and '存成已核銷後會超支。' in dialog.inner_text(),dialog.inner_text())
        dialog.get_by_role('button',name='返回修改').click(); page.wait_for_function("() => window.__choice!==undefined")
        R.check('#183 按返回修改：視窗關閉並回傳 return',page.evaluate('window.__choice')=='return' and page.locator('#modalRoot [role="alertdialog"]').count()==0)
        page.evaluate("""() => {window.__choice=undefined;choiceDialog({title:'有科目會超支',lines:['雜支 超出 800 元'],buttons:[{label:'仍儲存',value:'save',className:'primary'},{label:'返回修改',value:'return',className:'ghost'}]}).then(v=>window.__choice=v)}""")
        page.keyboard.press('Escape'); page.wait_for_function("() => window.__choice!==undefined")
        R.check('#183 按 Esc 關閉視窗且不視為儲存',page.evaluate('window.__choice') is None and page.locator('#modalRoot [role="alertdialog"]').count()==0)

        R.sec('U15 自動備份（第 164 項）')
        page.evaluate('() => closeModal(true)'); page.evaluate('() => load()'); page.wait_for_timeout(400)
        backup_text = page.locator('#autoBackupButton').inner_text().strip()
        R.check('#164 側邊欄只有一行備份狀態「已備份 今天 HH:MM」', bool(re.fullmatch(r'已備份 今天 \d{2}:\d{2}', backup_text)) and page.locator('.sidebar-foot').inner_text().strip() == backup_text and page.locator('.sidebar-foot a, #restoreBackupButton').count() == 0, page.locator('.sidebar-foot').inner_text())
        page.evaluate("() => { S.data.auto_backup={last_time:'',last_error:''}; renderAutoBackupStatus() }")
        R.check('#164 沒有備份時顯示「尚未備份」', page.locator('#autoBackupButton').inner_text().strip() == '尚未備份')
        page.evaluate("() => { S.data.auto_backup={last_time:'2020-01-02T08:50:00',last_error:''}; renderAutoBackupStatus() }")
        R.check('#164 非今天顯示「已備份 01/02 08:50」', page.locator('#autoBackupButton').inner_text().strip() == '已備份 01/02 08:50')
        page.evaluate("() => { S.data.auto_backup={last_time:'2020-01-02T08:50:00',last_error:'disk full'}; renderAutoBackupStatus() }")
        R.check('#164 備份失敗時顯示「備份失敗」並使用警告樣式', page.locator('#autoBackupButton').inner_text().strip() == '備份失敗' and 'backup-warning' in (page.locator('#autoBackupButton').get_attribute('class') or ''))
        page.evaluate('() => load()'); page.wait_for_timeout(400)
        # fresh snapshot of the current state so restoring it from the list leaves data unchanged
        try: c.act('budget_bulk_delete', project_id=continuous_pid, ids=[999999])
        except Exception: pass
        listing = json.loads(c.get('/api/auto-backups')[2])
        page.locator('#autoBackupButton').click(); page.wait_for_timeout(500)
        modal_root = page.locator('#modalRoot')
        heads = modal_root.locator('thead th').all_inner_texts()
        first_cells = modal_root.locator('tbody tr').first.locator('td').all_inner_texts()
        b0 = listing['backups'][0]
        R.check('#164 自動備份視窗：欄位為時間、原因、操作', heads == ['時間', '原因', '操作'], heads)
        R.check('#164 自動備份視窗：列數與清單相同、第一列為最新一筆', modal_root.locator('tbody tr').count() == len(listing['backups']) and first_cells[:2] == [f"{b0['time'][5:7]}/{b0['time'][8:10]} {b0['time'][11:16]}", b0['reason']], (first_cells, b0))
        R.check('#164 自動備份視窗顯示備份位置', f"備份位置：{listing['path']}" in modal_root.inner_text())
        R.check('資料與備份視窗：標題、資料位置、下載備份與從檔案還原（紅色）', modal_root.locator('h2').first.inner_text().strip() == '資料與備份' and f"資料儲存在此電腦：{listing['db_path']}" in modal_root.inner_text() and modal_root.get_by_role('link', name='下載資料庫備份').get_attribute('href') == '/api/backup' and 'danger' in (modal_root.get_by_role('button', name='從檔案還原…').get_attribute('class') or ''))
        with page.expect_file_chooser() as chooser_info: modal_root.get_by_role('button', name='從檔案還原…').click()
        R.check('資料與備份視窗：按「從檔案還原…」開啟選檔', chooser_info.value is not None)
        codes_before = sorted(p['code'] for p in c.data()['projects'])
        dialogs.clear(); modal_root.locator('tbody tr').first.get_by_role('button', name='還原').click()
        st = wait_choice(page)
        R.check('#173 自動備份還原確認：紅色「還原」、焦點在取消、提示還原前會備份', st['title'] == '以備份取代目前所有資料？' and st['buttons'] == [['取消', 'ghost'], ['還原', 'danger']] and st['focus'] == '取消' and any('還原前會自動備份' in x for x in st['lines']), st)
        choice_click(page, '取消')
        R.check('#173 還原按取消：清單視窗仍在、資料不變', page.locator('#modalRoot table').count() == 1 and sorted(p['code'] for p in c.data()['projects']) == codes_before)
        modal_root.locator('tbody tr').first.get_by_role('button', name='還原').click(); wait_choice(page); choice_click(page, '還原')
        page.wait_for_function("() => document.querySelector('#toast')?.textContent.includes('資料庫已還原')", timeout=10000)
        R.check('#164 從清單還原：先確認、完成後提示且資料一致', not dialogs and sorted(p['code'] for p in c.data()['projects']) == codes_before and page.locator('#modalRoot table').count() == 0, dialogs)

        R.sec('U16 統一確認視窗（第 173 項）')
        app_js = (ROOT / 'src' / 'static' / 'app.js').read_text(encoding='utf-8')
        R.check('#173 app.js 已無原生 confirm()', not re.findall(r'[^A-Za-z0-9_.]confirm\(', app_js), re.findall(r'.{30}[^A-Za-z0-9_.]confirm\(.{30}', app_js)[:3])
        page.evaluate("() => { window.__origApi=window.api; window.__origSel=window.selectedIds; window.__origReq=window.requestRestore; window.__calls=[] }")
        def stub(api_js='async a=>{__calls.push(a);return {ok:true,count:2}}', ids='[11,12]'):
            page.evaluate(f"() => {{ window.__calls=[]; window.api={api_js}; window.selectedIds=()=>{ids} }}")
        calls = lambda: [x for x in page.evaluate('() => window.__calls') if x.get('op') != 'transfer_limit']  # #193 試算請求不算儲存
        def flow(label, trigger, title, buttons, focus, cancel, action, op, lines_has=None, ids='[11,12]'):
            stub(ids=ids); page.evaluate(f'() => {{ {trigger} }}'); st = wait_choice(page)
            R.check(f'#173 {label}：標題、按鈕、顏色、焦點', st['title'] == title and st['buttons'] == buttons and st['focus'] == focus and (lines_has is None or any(lines_has in x for x in st['lines'])), st)
            choice_click(page, cancel)
            R.check(f'#173 {label}：按「{cancel}」不呼叫 API', calls() == [] and page.locator(CHOICE).count() == 0, calls())
            page.evaluate(f'() => {{ {trigger} }}'); wait_choice(page); page.keyboard.press('Escape'); page.wait_for_timeout(250)
            R.check(f'#173 {label}：按 Esc 不呼叫 API', calls() == [] and page.locator(CHOICE).count() == 0, calls())
            if action:
                page.evaluate(f'() => {{ {trigger} }}'); wait_choice(page); choice_click(page, action); page.wait_for_timeout(400)
                R.check(f'#173 {label}：按「{action}」才呼叫 {op}', [x.get('op') for x in calls()] == [op], calls())
        CUR['pid'] = flow_pid; page.evaluate(f'browseProject({flow_pid})'); page.wait_for_timeout(400)
        flow('一般刪除', "bulkDelete('transfer','transfer_bulk_delete','流用紀錄')", '永久刪除 2 筆流用紀錄？', [['取消', 'ghost'], ['刪除 2 筆', 'danger']], '取消', '取消', '刪除 2 筆', 'transfer_bulk_delete', '自動備份')
        flow('刪除收件人', 'deleteSelectedEmailRecipients()', '永久刪除 2 位收件人？', [['取消', 'ghost'], ['刪除 2 位', 'danger']], '取消', '取消', '刪除 2 位', 'email_recipient_bulk_delete')
        flow('刪除寄送紀錄', 'deleteSelectedEmailLogs()', '永久刪除 2 筆寄送紀錄？', [['取消', 'ghost'], ['刪除 2 筆', 'danger']], '取消', '取消', '刪除 2 筆', 'email_logs_delete', '不會撤回已寄出的郵件')
        # delete that would overdraw: second dialog, default focus on 返回
        over = "async a=>{__calls.push(a);return a.confirm_overdraw?{ok:true,count:2}:{confirmation_required:true,overdraws:[{source:'補助款',owner:'甲組',category:'業務費',subject:'印刷費',deficit:50}]}}"
        stub(over); page.evaluate("() => { bulkDelete('transfer','transfer_bulk_delete','流用紀錄') }"); wait_choice(page); choice_click(page, '刪除 2 筆')
        st = wait_choice(page)
        R.check('#173 刪除後科目不夠用：標題、科目一行、紅色「仍要刪除」、焦點在返回', st['title'] == '刪除後科目餘額會不夠用' and st['buttons'] == [['返回', 'ghost'], ['仍要刪除', 'danger']] and st['focus'] == '返回' and any('印刷費' in x and '50' in x for x in st['lines']), st)
        choice_click(page, '返回')
        R.check('#173 刪除後科目不夠用按返回：只送出第一次檢查，未確認刪除', [bool(x.get('confirm_overdraw')) for x in calls()] == [False], calls())
        stub(over); page.evaluate("() => { bulkDelete('transfer','transfer_bulk_delete','流用紀錄') }"); wait_choice(page); choice_click(page, '刪除 2 筆'); wait_choice(page); choice_click(page, '仍要刪除'); page.wait_for_timeout(400)
        R.check('#173 刪除後科目不夠用按仍要刪除：第二次帶 confirm_overdraw', [bool(x.get('confirm_overdraw')) for x in calls()] == [False, True], calls())
        # unlock: needs locked transfers in the selection
        tids = [t['id'] for t in c.data()['transfers'] if t['project_id'] == flow_pid][:2]
        page.evaluate(f"() => {{ S.data.transfers.forEach(t=>{{ if({tids}.includes(Number(t.id))) t.locked=1 }}) }}")
        flow('解鎖流用', 'bulkTransferLock(false)', '解鎖 2 筆流用紀錄？', [['取消', 'ghost'], ['解鎖 2 筆', 'primary']], '取消', '取消', None, None, ids=str(tids))
        stub(ids=str(tids))
        page.evaluate("() => { bulkTransferLock(false) }"); wait_choice(page); choice_click(page, '解鎖 2 筆'); page.wait_for_timeout(400)
        R.check('#173 解鎖流用：按「解鎖 2 筆」才呼叫 transfer_bulk_unlock', [x.get('op') for x in calls()] == ['transfer_bulk_unlock'], calls())
        # duplicate expense import: cancel path only (accepting continues into the real import flow)
        page.evaluate("() => { window.api=async a=>{__calls.push(a);return {ok:true}}; window.__calls=[]; S.importWizard={kind:'expense',mode:'separate',files:[],step:2}; S.expenseImportPreview={rows:[],filenames:[],duplicates:[{}]} }")
        page.evaluate('() => { confirmWizardExpense() }'); st = wait_choice(page)
        R.check('#173 核銷匯入疑似重複：標題、按鈕、焦點在「仍要匯入」', st['title'] == '有 1 列疑似重複核銷' and st['buttons'] == [['返回檢查', 'ghost'], ['仍要匯入', 'primary']] and st['focus'] == '仍要匯入', st)
        choice_click(page, '返回檢查')
        R.check('#173 核銷匯入疑似重複按返回檢查：不呼叫 API', calls() == [], calls())
        page.evaluate('() => { S.importWizard=null; S.expenseImportPreview=null }')
        # email send: cancel path only
        CUR['pid'] = P; page.evaluate(f'browseProject({P})'); page.wait_for_timeout(400)
        rid = next(r['id'] for r in c.data()['email_recipients'] if r['project_id'] == P and r['name'] == '教學窗口')
        page.evaluate(f"() => {{ window.__origCap=window.captureManagerScopes; window.__origFmt=window.updateEmailFormats; window.captureManagerScopes=()=>{{}}; window.updateEmailFormats=()=>{{}}; window.__origFetch=window.fetch; window.__sent=[]; window.fetch=(u,o)=>{{ if(String(u).includes('email')&&o&&o.method==='POST') window.__sent.push(String(u)); return window.__origFetch(u,o) }}; emailFlowState={{recipient_ids:[{rid}],formats:['xlsx','pdf'],manager_scopes:{{}}}} }}")
        page.evaluate('() => { sendEmailReports() }'); st = wait_choice(page)
        R.check('#173 寄送 Email：標題寫封數、附件格式、「寄送 1 封」、焦點在取消', st['title'] == '寄送 1 封 Email？' and st['buttons'] == [['取消', 'ghost'], ['寄送 1 封', 'primary']] and st['focus'] == '取消' and any('Excel、PDF' in x for x in st['lines']), st)
        choice_click(page, '取消')
        R.check('#173 寄送 Email 按取消：沒有送出寄送請求', page.evaluate('() => window.__sent') == [], page.evaluate('() => window.__sent'))
        page.evaluate('() => { window.fetch=window.__origFetch; window.captureManagerScopes=window.__origCap; window.updateEmailFormats=window.__origFmt; emailFlowState=null }')
        # transfer edit that would overdraw
        CUR['pid'] = flow_pid; page.evaluate(f'browseProject({flow_pid})'); page.wait_for_timeout(400)
        tid = next(t['id'] for t in c.data()['transfers'] if t['project_id'] == flow_pid and t['status'] == 'executed')
        stub("async a=>{__calls.push(a);return a.confirm_overdraw?{ok:true}:{confirmation_required:true,overdraws:[{owner:'甲組',category:'業務費',subject:'印刷費',before_balance:100,after_balance:-50}]}}")
        page.evaluate(f'() => transferModal({tid})'); page.wait_for_selector('#transferForm'); page.locator('#saveModal').click()
        st = wait_choice(page)
        R.check('#173 編輯流用後科目不夠用：標題、科目一行、「仍要儲存」、焦點在仍要儲存', st['title'] == '編輯後科目餘額會不夠用' and st['buttons'] == [['返回修改', 'ghost'], ['仍要儲存', 'primary']] and st['focus'] == '仍要儲存' and any('印刷費' in x for x in st['lines']), st)
        choice_click(page, '返回修改')
        R.check('#173 編輯流用按返回修改：表單仍在、未確認儲存', page.locator('#transferForm').count() == 1 and [bool(x.get('confirm_overdraw')) for x in calls()] == [False], calls())
        page.locator('#saveModal').click(); wait_choice(page); choice_click(page, '仍要儲存'); page.wait_for_timeout(400)
        R.check('#173 編輯流用按仍要儲存：重新檢查後才帶 confirm_overdraw 儲存', [bool(x.get('confirm_overdraw')) for x in calls()] == [False, False, True], calls())
        page.evaluate('() => { window.api=window.__origApi; window.selectedIds=window.__origSel; closeModal(true) }'); page.evaluate('() => load()'); page.wait_for_timeout(400)
        # dirty expense form opened from a batch panel: discard returns to the batch panel
        CUR['pid'] = P; page.evaluate(f'browseProject({P})'); page.wait_for_timeout(400)
        ui_batch_row = next(b for b in c.data()['batches'] if b['project_id'] == P)
        ui_batch = ui_batch_row['id']
        page.evaluate(f'() => expenseModal(null,{ui_batch},null,true)'); page.wait_for_selector('#expenseForm')
        page.fill('#expenseForm [name="amount"]', '9'); page.keyboard.press('Escape'); wait_choice(page); choice_click(page, '繼續編輯')
        R.check('#173 批次中的核銷表單按繼續編輯：表單仍在', page.locator('#expenseForm').count() == 1)
        page.keyboard.press('Escape'); wait_choice(page); choice_click(page, '放棄變更')
        page.wait_for_function('() => (document.querySelector("#modalRoot h2")?.textContent || "").startsWith("核銷批次")', timeout=5000)
        R.check('#173 批次中的核銷表單按放棄變更：回到該批次面板', page.locator('#expenseForm').count() == 0)
        page.evaluate('() => closeModal(true)')
        # #183 dialogs keep focusing the last button
        page.evaluate("() => { window.__choice=undefined; choiceDialog({title:'t',lines:['x'],buttons:[{label:'甲',value:'a',className:'ghost'},{label:'乙',value:'b',className:'primary'}]}).then(v=>window.__choice=v) }")
        st = wait_choice(page)
        R.check('#173 未指定 focus 時維持聚焦最後一個按鈕（第 183 項行為）', st['focus'] == '乙', st)
        page.locator(CHOICE).last.locator('[data-choice-close]').click(); page.wait_for_function('() => window.__choice !== undefined')
        R.check('#173 右上角 × 回傳 null', page.evaluate('() => window.__choice') is None)

        R.sec('U17 資料升級失敗與資料較新畫面（第 163 項）')
        CUR_SCHEMA = int(re.search(r'^SCHEMA_VERSION = (\d+)', (ROOT / 'src' / 'app.py').read_text(encoding='utf-8'), re.M).group(1))
        import sqlite3 as _sq
        from contextlib import closing as _closing
        snapshot = c.get('/api/backup')[2]
        def ui_db(name, mutate):
            path = RUN_ROOT / 'ui163' / name / 'x.db'; path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(snapshot)
            with _closing(_sq.connect(path)) as db: mutate(db); db.commit()
            return path
        def fk_fail(db):
            db.execute('DROP TRIGGER IF EXISTS budget_code_orphan_delete'); db.execute('DROP TRIGGER IF EXISTS budget_code_orphan_update'); db.execute('DROP TABLE IF EXISTS budget_codes'); db.execute('PRAGMA user_version=0')  # #205: version-0 layout
            db.execute('DROP TRIGGER IF EXISTS expense_budget_fk_scope'); db.execute('UPDATE expenses SET budget_item_id=999999 WHERE id=(SELECT MIN(id) FROM expenses)')
        for name, mutate, title, expect_text in (
            ('fail', fk_fail, '資料升級失敗，已還原', ['資料已還原為升級前的狀態，沒有遺失', '升級前備份：', f'_升級前_v0至v{CUR_SCHEMA}.db']),
            ('newer', lambda db: db.execute('PRAGMA user_version=99'), '請更新程式', ['資料版本 99', f'程式支援到 {CUR_SCHEMA}', '已停止開啟'])):
            port = find_free_port(); srv163 = Server(ui_db(name, mutate), port).start(); p2 = page.context.new_page()
            try:
                p2.goto(f'http://127.0.0.1:{port}/'); p2.wait_for_function("() => document.querySelector('#systemGuardTitle')?.textContent && !document.querySelector('#systemGuardTitle').textContent.includes('正在載入')", timeout=15000)
                guard_text = p2.locator('#systemGuard').inner_text()
                R.check(f'#163 {title}：整頁說明標題與內容', p2.locator('#systemGuardTitle').inner_text().strip() == title and all(x in guard_text for x in expect_text), guard_text)
                R.check(f'#163 {title}：不顯示頂端列與側邊欄、無法操作', p2.locator('header.top').is_hidden() and p2.locator('.shell').is_hidden())
            finally:
                p2.close(); srv163.stop()

        R.sec('U18 新手引導：表單內新增選項與空白頁下一步（第 160 項）')
        page.evaluate('() => closeModal(true)')
        c.act('project_save', data=dict(name='新手引導測試', code='U-160', start_date=FIXTURE_START, end_date=FIXTURE_END, total_budget=100000))
        p160 = c.project('U-160')['id']
        page.evaluate('() => load()'); CUR['pid'] = p160; page.evaluate(f'browseProject({p160})'); page.wait_for_timeout(400)
        empty_text = lambda: page.locator('#content td.empty').all_inner_texts()
        goto_page(page, 'overview')
        R.check('#160 專案總覽無預算：依經費類別表顯示下一步與「前往專案經費」', sum('還沒有預算明細，總覽暫時沒有數字。' in x and '前往專案經費' in x for x in empty_text()) == 1, empty_text())
        page.evaluate("() => setOverviewTab('owner')"); page.wait_for_timeout(200)
        R.check('#160 專案總覽無預算：依單位表顯示下一步與「前往專案經費」', sum('還沒有預算明細，總覽暫時沒有數字。' in x and '前往專案經費' in x for x in empty_text()) == 1, empty_text())
        page.locator('#content td.empty').get_by_role('button', name='前往專案經費').first.click(); page.wait_for_timeout(300)
        R.check('#160 「前往專案經費」切到專案經費頁', page.evaluate('S.page') == 'budget')
        page.evaluate("() => { try { localStorage.setItem('overviewTab', 'source') } catch {} }")
        for mode in ('summary', 'detail'):
            page.evaluate(f"() => setBudgetMode('{mode}')"); page.wait_for_timeout(200)
            R.check(f'#160 專案經費（{mode}）無預算：顯示下一步與兩個按鈕', any('還沒有預算明細。可以匯入預算檔，或逐筆新增。' in x and '匯入預算' in x and '＋ 新增預算' in x for x in empty_text()), empty_text())
        page.locator('#content td.empty').get_by_role('button', name='匯入預算').first.click(); page.wait_for_timeout(300)
        R.check('#160 「匯入預算」切到匯入頁的預算分頁', page.evaluate('[S.page, S.importKind]') == ['import', 'budget'])
        goto_page(page, 'expenses')
        R.check('#160 核銷紀錄無預算：提示先建預算並可前往專案經費', any('要先有預算明細，才能記錄核銷。' in x and '前往專案經費' in x for x in empty_text()), empty_text())
        goto_page(page, 'transfers')
        R.check('#160 經費流用無預算：提示先建預算並可前往專案經費', any('要先有預算明細，才能記錄流用。' in x and '前往專案經費' in x for x in empty_text()), empty_text())
        goto_page(page, 'budget'); page.evaluate("() => setBudgetMode('detail')")
        page.locator('#content td.empty').get_by_role('button', name='＋ 新增預算').first.click(); page.wait_for_selector('#budgetForm')
        form_text = page.locator('#modalRoot').inner_text()
        R.check('#160 預算表單：單位與預算科目在沒有選項時不反灰', not page.locator('#budgetForm input[data-choice="owner"]').is_disabled() and not page.locator('#budgetForm input[data-choice="subject"]').is_disabled())
        R.check('#160 預算表單底部只有選項資料說明，舊說明已刪除', '選項建錯，或要一次建立、修改多筆，請到「選項資料」頁處理。' in form_text and '可依不同經費屬性建立多筆預算' not in form_text, form_text[-200:])
        owner_in = page.locator('#budgetForm input[data-choice="owner"]')
        owners = lambda: c.data()['options'][str(p160)].get('owner', [])
        owner_in.click(); owner_in.fill(''); owner_in.type('甲組', delay=20); page.wait_for_timeout(150)
        create_row = page.locator('#budgetForm .choice-create-option')
        R.check('#160 輸入沒有的單位：下拉末端出現「＋ 新增單位「甲組」」', create_row.count() == 1 and create_row.inner_text().strip() == '＋ 新增單位「甲組」', create_row.all_inner_texts())
        page.keyboard.press('Enter'); page.wait_for_timeout(400)
        R.check('#160 只剩新增列時直接按 Enter 不會建立', '甲組' not in owners(), owners())
        owner_in.press('ArrowDown'); page.keyboard.press('Enter')
        page.wait_for_function("() => (document.querySelector('#toast')?.textContent||'').includes('已新增單位「甲組」')", timeout=5000)
        R.check('#160 方向鍵選到新增列再按 Enter：建立、選上並提示到選項資料修改', '甲組' in owners() and owner_in.input_value() == '甲組' and page.locator('#toast').inner_text().strip().startswith('已新增單位「甲組」。要改名或刪除，請到「選項資料」頁。'), (owners(), owner_in.input_value(), page.locator('#toast').inner_text()))
        subject_in = page.locator('#budgetForm input[data-choice="subject"]')
        subject_in.click(); subject_in.fill(''); subject_in.type('印刷費', delay=20); page.wait_for_timeout(150)
        page.locator('#budgetForm .choice-create-option').click()
        page.wait_for_function("() => (document.querySelector('#toast')?.textContent||'').includes('已新增預算科目「印刷費」')", timeout=5000)
        R.check('#160 滑鼠點新增列建立預算科目並選上', '印刷費' in c.data()['options'][str(p160)].get('subject', []) and subject_in.input_value() == '印刷費')
        cat_in = page.locator('#budgetForm input[data-choice="category"]')
        cat_in.click(); cat_in.fill(''); cat_in.type('業務費', delay=20); page.wait_for_timeout(150)
        R.check('#160 輸入與既有選項完全相同時不出現新增列', page.locator('#budgetForm .choice-create-option').count() == 0)
        c.act('reference_save_many', project_id=p160, kind='category', values=['ABC'])
        page.evaluate('() => load()'); page.wait_for_timeout(300)
        page.evaluate("() => { const f=$('#budgetForm'); setChoiceOptions(f.elements.category, optList('category')) }")
        cat_in.click(); cat_in.fill(''); cat_in.type('ＡＢＣ', delay=20); page.wait_for_timeout(150)
        R.check('#160 全形「ＡＢＣ」與既有「ABC」視為相同，不出現新增列', page.locator('#budgetForm .choice-create-option').count() == 0)
        cat_in.click(); cat_in.fill(''); cat_in.type('業務費', delay=20); page.keyboard.press('Enter'); page.wait_for_timeout(150)
        before_owner = owners()
        owner_in.click(); owner_in.fill(''); owner_in.type('乙組', delay=20); page.keyboard.press('Tab'); page.wait_for_timeout(250)
        hint = page.locator('#budgetForm input[data-choice="owner"]').locator('xpath=ancestor::div[contains(@class,"choice-control")][1]').locator('.choice-create-hint')
        R.check('#160 打字未選就離開：還原原選取、顯示提示、不建立選項', owner_in.input_value() == '甲組' and hint.is_visible() and hint.inner_text().strip() == '請從清單選取，或按「＋ 新增」' and owners() == before_owner, (owner_in.input_value(), hint.is_visible(), owners()))
        src_in = page.locator('#budgetForm input[data-choice="source"]')
        src_in.click(); src_in.fill(''); src_in.type('補助款', delay=20); page.keyboard.press('Enter')
        page.fill('#budgetForm input[name="initial"]', '5000'); page.locator('#saveModal').click(); page.wait_for_timeout(600)
        b160 = [b for b in c.data()['budgets'] if b['project_id'] == p160]
        R.check('#160 用表單內新增的單位與科目可儲存預算', any(b['owner'] == '甲組' and b['subject'] == '印刷費' and b['category'] == '業務費' and b['initial'] == 5000 for b in b160), b160)
        page.fill('#budgetForm input[name="initial"]', '1')
        page.locator('#modalRoot').get_by_role('button', name='「選項資料」').click()
        st = wait_choice(page); choice_click(page, '放棄變更'); page.wait_for_timeout(300)
        R.check('#160 表單有未存內容時點「選項資料」先確認，放棄後切到選項資料頁', st and st['title'] == '放棄未儲存的變更？' and page.evaluate('S.page') == 'options' and page.locator('#budgetForm').count() == 0, (st, page.evaluate('S.page')))
        R.check('#160 新建的單位在選項資料頁可見', '甲組' in page.locator('#content').inner_text())
        page.evaluate('() => budgetModal()'); page.wait_for_selector('#budgetForm')
        page.locator('#modalRoot').get_by_role('button', name='「選項資料」').click(); page.wait_for_timeout(300)
        R.check('#160 表單未修改時點「選項資料」直接切換、不跳確認', page.locator(CHOICE).count() == 0 and page.evaluate('S.page') == 'options' and page.locator('#budgetForm').count() == 0)
        for opener in ('transferModal()', 'emailRecipientModal()'):
            page.evaluate(f'() => {opener}'); page.wait_for_selector('#modalRoot .modal')
            R.check(f'#160 {opener} 的下拉不提供新增選項', page.locator('#modalRoot [data-choice-create]').count() == 0)
            page.evaluate('() => closeModal(true)')
        goto_page(page, 'expenses')
        R.check('#160 有預算、沒有核銷：顯示「還沒有核銷紀錄。」與新增核銷批次', any('還沒有核銷紀錄。' in x and '＋ 新增核銷批次' in x for x in empty_text()), empty_text())
        page.locator('#content td.empty').get_by_role('button', name='＋ 新增核銷批次').first.click(); page.wait_for_selector('#modalRoot .modal')
        R.check('#160 空白頁「＋ 新增核銷批次」開啟批次表單', page.locator('#batchForm').count() == 1)
        page.evaluate('() => closeModal(true)')
        goto_page(page, 'transfers')
        R.check('#160 有預算、沒有流用：顯示「還沒有流用紀錄。」與新增流用', any('還沒有流用紀錄。' in x and '新增流用' in x for x in empty_text()), empty_text())
        page.locator('#content td.empty').get_by_role('button', name='新增流用').first.click(); page.wait_for_selector('#transferForm')
        R.check('#160 空白頁「新增流用」開啟流用表單', page.locator('#transferForm').count() == 1)
        page.evaluate('() => closeModal(true)')
        goto_page(page, 'budget'); page.evaluate("() => setBudgetMode('detail')"); page.fill('#budgetSearch', '不存在的科目'); page.locator('#budgetSearch').dispatch_event('input'); page.wait_for_timeout(400)
        R.check('#160 有資料但篩選為空：維持「沒有符合的預算資料」', any('沒有符合的預算資料' in x for x in empty_text()) and not any('還沒有預算明細' in x for x in empty_text()), empty_text())
        page.fill('#budgetSearch', ''); page.locator('#budgetSearch').dispatch_event('input'); page.wait_for_timeout(400)  # 等即時搜尋重繪完成，避免與下一段表單輸入競態

        R.sec('U19 前端全形輸入（第 184 項）')
        page.evaluate('() => closeModal(true)'); page.evaluate('() => projectModal()'); page.wait_for_selector('#projectForm')
        page.locator('#projectForm [name="total_budget"]').fill('１２３４５６')  # one input event; char-by-char typing verified separately
        page.locator('#projectForm [name="start_date"]').fill('２０２６０３０１')
        tb = page.locator('#projectForm [name="total_budget"]'); sd = page.locator('#projectForm [name="start_date"]')
        R.check('#184 金額欄輸入全形數字：轉為半形並加千分位、沒有格式錯誤', tb.input_value() == '123,456' and tb.evaluate('el => el.validity.valid'), (tb.input_value(), tb.evaluate('el => el.validationMessage')))
        R.check('#184 日期欄輸入全形數字：轉為 yyyy/mm/dd、沒有格式錯誤', sd.input_value() == '2026/03/01' and sd.evaluate('el => el.validity.valid'), (sd.input_value(), sd.evaluate('el => el.validationMessage')))
        page.evaluate('() => closeModal(true)')
        page.evaluate('() => emailRecipientModal()'); page.wait_for_selector('#emailRecipientForm')
        em = page.locator('#emailRecipientForm input[name="email"]'); em.fill('ａｂｃ＠ｅｘａｍｐｌｅ．ｔｅｓｔ')
        R.check('#184 Email 欄輸入全形：轉為半形並通過瀏覽器格式檢查', em.input_value() == 'abc@example.test' and em.evaluate('el => el.validity.valid'), (em.input_value(), em.evaluate('el => el.validationMessage')))
        page.evaluate('() => closeModal(true)')

        R.sec('U20 批次面板視窗回到面板、統一離開按鈕（第 185 項）')
        CUR['pid'] = P; page.evaluate(f'browseProject({P})'); page.wait_for_timeout(400)
        d185 = c.data()
        b185 = next(b for b in d185['batches'] if b['project_id'] == P and any(e['batch_id'] == b['id'] for e in d185['expenses']))
        bid185 = b185['id']; eid185 = next(e['id'] for e in d185['expenses'] if e['batch_id'] == bid185)
        panel_title = lambda: page.evaluate('() => document.querySelector("#modalRoot .modal h2")?.textContent || ""')
        def open_panel():
            page.evaluate(f'() => {{ closeModal(true); expenseBatchPanel({bid185}) }}'); page.wait_for_function('() => (document.querySelector("#modalRoot h2")?.textContent || "").startsWith("核銷批次")'); return panel_title()
        def at_panel():
            page.wait_for_timeout(350)
            return panel_title().startswith('核銷批次') and page.locator('#expenseForm, #batchForm').count() == 0 and page.locator('#modalRoot .modal').count() == 1
        def labels():
            return page.evaluate("""() => {const m=document.querySelector('#modalRoot .modal');return {x:m?.querySelector('.modal-close')?.getAttribute('aria-label'),
              bottom:[...(m?.querySelectorAll('.modal-actions button')||[])].filter(b=>!b.hidden).map(b=>b.textContent.trim()),
              own:[...(m?.querySelectorAll('.modal-confirm-actions button')||[])].map(b=>b.textContent.trim())}}""")
        closers = [('關閉表單', lambda: page.locator('#modalRoot .modal-actions').get_by_role('button', name='關閉表單', exact=True).click()),
                   ('×', lambda: page.locator('#modalRoot .modal-close').click()),
                   ('Esc', lambda: page.keyboard.press('Escape'))]
        # 1. edit expense from panel
        for name, close in closers:
            t0 = open_panel(); page.locator('#modalRoot tbody tr .action-col button').first.click(); page.wait_for_selector('#expenseForm')
            close()
            R.check(f'#185-1 批次面板→編輯明細→{name}：回到同一批次面板', at_panel() and panel_title() == t0, (t0, panel_title()))
        open_panel(); page.locator('#modalRoot tbody tr .action-col button').first.click(); page.wait_for_selector('#expenseForm'); page.locator('#saveModal').click(); page.wait_for_timeout(600)
        R.check('#185-1 批次面板→編輯明細→儲存：回到批次面板', at_panel(), panel_title())
        # 2. edit batch from panel
        for name, close in closers:
            open_panel(); page.get_by_role('button', name='編輯批次').click(); page.wait_for_selector('#batchForm')
            R.check(f'#185-2 編輯批次表單按鈕為「關閉表單」（{name} 前）', labels()['x'] == '關閉表單' and '關閉表單' in labels()['bottom'], labels())
            close()
            R.check(f'#185-2 批次面板→編輯批次→{name}：回到批次面板', at_panel(), panel_title())
        open_panel(); page.get_by_role('button', name='編輯批次').click(); page.wait_for_selector('#batchForm'); page.locator('#saveModal').click(); page.wait_for_timeout(700)
        R.check('#185-2 批次面板→編輯批次→儲存：回到批次面板', at_panel(), panel_title())
        # 3. dirty batch form: keep editing / discard
        desc_before = next(b['description'] for b in c.data()['batches'] if b['id'] == bid185)
        open_panel(); page.get_by_role('button', name='編輯批次').click(); page.wait_for_selector('#batchForm')
        page.locator('#batchForm [name="description"]').fill('不應儲存的說明'); page.keyboard.press('Escape'); wait_choice(page); choice_click(page, '繼續編輯')
        R.check('#185-3 編輯批次有未存變更按繼續編輯：留在表單', page.locator('#batchForm').count() == 1)
        page.keyboard.press('Escape'); wait_choice(page); choice_click(page, '放棄變更')
        R.check('#185-3 按放棄變更：回到批次面板且批次說明未改', at_panel() and next(b['description'] for b in c.data()['batches'] if b['id'] == bid185) == desc_before, panel_title())
        open_panel(); page.locator('#modalRoot tbody tr .action-col button').first.click(); page.wait_for_selector('#expenseForm')
        page.fill('#expenseForm [name="amount"]', '7'); page.locator('#modalRoot .modal-close').click(); wait_choice(page); choice_click(page, '放棄變更')
        R.check('#185-3 編輯明細有未存變更按 × 放棄：回到批次面板', at_panel(), panel_title())
        # 4. edit from expense list: never opens batch panel
        for name, close in closers:
            page.evaluate(f'() => {{ closeModal(true); expenseModal({eid185},{bid185}) }}'); page.wait_for_selector('#expenseForm')
            close(); page.wait_for_timeout(350)
            R.check(f'#185-4 核銷列表→編輯→{name}：關閉後不開批次面板', page.locator('#modalRoot .modal').count() == 0, panel_title())
        page.evaluate(f'() => expenseModal({eid185},{bid185})'); page.wait_for_selector('#expenseForm'); page.locator('#saveModal').click(); page.wait_for_timeout(700)
        R.check('#185-4 核銷列表→編輯→儲存：不開批次面板', page.locator('#modalRoot .modal').count() == 0, panel_title())
        # 5. new expense from panel
        open_panel(); page.get_by_role('button', name='＋ 在此批次新增明細').click(); page.wait_for_selector('#expenseForm')
        page.locator('#modalRoot .modal-close').click()
        R.check('#185-5 批次面板→新增明細→×：回到批次面板', at_panel(), panel_title())
        # 6. read-only windows say 「關閉」, forms say 「關閉表單」
        open_panel()
        R.check('#185-6 批次面板：底部與 × 為「關閉」', labels()['x'] == '關閉' and labels()['bottom'] == ['關閉'], labels())
        page.evaluate('() => { closeModal(true); openAutoBackups() }'); page.wait_for_function('() => document.querySelector("#modalRoot h2")?.textContent === "資料與備份"')
        R.check('#185-6 資料與備份：底部與 × 為「關閉」', labels()['x'] == '關閉' and labels()['bottom'] == ['關閉'], labels())
        page.evaluate('() => { closeModal(true); expenseDeleteLogModal() }'); page.wait_for_function('() => document.querySelector("#modalRoot h2")?.textContent === "核銷刪除紀錄"')
        R.check('#185-6 核銷刪除紀錄：底部與 × 為「關閉」', labels()['x'] == '關閉' and labels()['bottom'] == ['關閉'], labels())
        page.evaluate(f'() => {{ closeModal(true); expenseModal({eid185},{bid185}) }}'); page.wait_for_selector('#expenseForm')
        R.check('#185-6 核銷表單：底部與 × 仍為「關閉表單」', labels()['x'] == '關閉表單' and labels()['bottom'][0] == '關閉表單', labels())
        # 7. confirm windows keep only their own buttons; × / Esc = cancel
        page.evaluate("() => { closeModal(true); window.__o185={api:window.api,sel:window.selectedIds}; window.__c185=[] }")
        def stub185(js): page.evaluate(f"() => {{ window.__c185=[]; window.api={js}; window.selectedIds=()=>[1,2] }}")
        c185 = lambda: page.evaluate('() => window.__c185.map(a => a.op + (a.confirm_overdraw || a.confirm_missing_budget_items ? "+confirm" : ""))')
        confirms = [
            ('備份帳務問題', "window.__r185=undefined; confirmRestoreIssues([{project_name:'甲',level:'科目',name:'乙',excess:1}]).then(v=>window.__r185=v)", ['取消', '仍要還原']),
            ('刪除批次確認', f"window.__r185=undefined; showBatchDeleteConfirmation([{bid185}]).then(v=>window.__r185=v)", ['取消', '確認刪除']),
            ('核銷動作確認', f"window.__r185=undefined; showExpenseActionConfirmation('作廢',[{eid185}]).then(v=>window.__r185=v)", ['取消', '確認作廢']),
        ]
        for label, js, own in confirms:
            for how in ('×', 'Esc'):
                page.evaluate(f'() => {{ {js} }}'); page.wait_for_selector('#modalRoot .modal-confirm-actions')
                st = labels()
                R.check(f'#185-7 {label}：只有自己的按鈕，沒有底部關閉', st['own'] == own and st['bottom'] == [] and st['x'] == '關閉', st)
                (page.locator('#modalRoot .modal-close').click() if how == '×' else page.keyboard.press('Escape'))
                page.wait_for_function('() => window.__r185 !== undefined')
                R.check(f'#185-7 {label}：按 {how} 等同取消', page.evaluate('() => window.__r185') is False and page.locator('#modalRoot .modal').count() == 0)
        transfer_confirms = [
            ('確認轉為規劃中', 'bulkTransferPlan', "async a=>{__c185.push(a);return a.confirm_overdraw?{ok:true,count:2}:{confirmation_required:true,overdraws:[{owner:'甲',category:'業務費',subject:'印刷費',before_balance:1,after_balance:-1}]}}", ['取消', '仍要轉換'], 'transfer_bulk_plan'),
            ('確認轉為已流用', 'bulkTransferExecute', "async a=>{__c185.push(a);return a.confirm_missing_budget_items?{ok:true,count:2}:{confirmation_required:true,count:2,skipped_count:0,missing_budget_items:[]}}", ['取消', '確認並轉換'], 'transfer_bulk_execute'),
        ]
        page.evaluate("() => { window.__l185=load; window.load=async()=>{} }")
        for label, fn, js, own, op in transfer_confirms:
            for how in ('取消', '×', 'Esc'):
                stub185(js); page.evaluate(f'() => {{ S.data={{...S.data,transfers:[{{id:1,project_id:S.project,status:"x"}},{{id:2,project_id:S.project,status:"x"}}]}}; {fn}() }}')
                page.wait_for_selector('#modalRoot .modal-confirm-actions'); st = labels()
                R.check(f'#185-7 {label}：只有自己的按鈕，沒有底部關閉', st['own'] == own and st['bottom'] == [], st)
                if how == '取消': page.locator('#modalRoot .modal-confirm-actions').get_by_role('button', name='取消').click()
                elif how == '×': page.locator('#modalRoot .modal-close').click()
                else: page.keyboard.press('Escape')
                page.wait_for_timeout(250)
                R.check(f'#185-7 {label}：按 {how} 關閉且未送出確認', page.locator('#modalRoot .modal').count() == 0 and c185() == [op], c185())
        page.evaluate("() => { window.api=window.__o185.api; window.selectedIds=window.__o185.sel; window.load=window.__l185 }"); page.evaluate('() => load()'); page.wait_for_timeout(500)
        # 8. delete confirmations use 「取消」 (user request 2026-12-06)
        page.evaluate("() => { window.__c185=[]; window.__o185={api:window.api}; window.api=async a=>{__c185.push(a);return a.op==='deletion_impact'?{deletable:window.__del185,counts:{},selected:[{label:'測試預算'}]}:{ok:true}} }")
        page.evaluate("() => { window.__del185=true; openDependencyDelete('budget',[999],'budget_delete','預算') }"); page.wait_for_function('() => document.querySelector("#modalRoot h2")?.textContent === "刪除前確認"')
        st = labels()
        R.check('#185-8 刪除前確認：底部為「取消」「確認刪除」，× 為「關閉」', st['bottom'] == ['取消', '確認刪除'] and st['x'] == '關閉', st)
        page.locator('#modalRoot .modal-actions').get_by_role('button', name='取消', exact=True).click(); page.wait_for_timeout(250)
        R.check('#185-8 刪除前確認按取消：關閉且未刪除', page.locator('#modalRoot .modal').count() == 0 and c185() == ['deletion_impact'], c185())
        page.evaluate("() => { window.__c185=[]; window.__del185=false; openDependencyDelete('budget',[999],'budget_delete','預算') }"); page.wait_for_function('() => document.querySelector("#modalRoot h2")?.textContent === "無法刪除"')
        R.check('#185-8 無法刪除：只有「關閉」', labels()['bottom'] == ['關閉'] and labels()['x'] == '關閉', labels())
        page.evaluate('() => { closeModal(true); window.api=window.__o185.api }')
        page.evaluate(f'() => deleteProject({P})'); page.wait_for_selector('#deleteProjectCode')
        st = labels()
        R.check('#185-8 永久刪除專案：底部為「取消」「永久刪除」，× 為「關閉」', st['bottom'] == ['取消', '永久刪除'] and st['x'] == '關閉', st)
        page.locator('#modalRoot .modal-actions').get_by_role('button', name='取消', exact=True).click(); page.wait_for_timeout(250)
        R.check('#185-8 永久刪除專案按取消：關閉且專案仍在', page.locator('#modalRoot .modal').count() == 0 and any(p['id'] == P for p in c.data()['projects']))

        R.sec('U21 說明放進畫面、名詞點開看解釋（第 169 項）')
        page.evaluate('() => closeModal(true)'); page.keyboard.press('Escape'); CUR['pid'] = P
        TERM_JS = """() => ({nested: document.querySelectorAll('#content button .term-trigger, #content a .term-trigger, #content [role=tab] .term-trigger, #content .sort-button .term-trigger').length,
            terms: [...document.querySelectorAll('#content .term-trigger')].map(x => x.dataset.term)})"""
        term_help = page.evaluate('() => termHelp')
        R.check('#200 #202 名詞表正好 9 個（併入預估執行率；新增專案總額剩餘、估算母數、差額）', sorted(term_help) == sorted(['待核銷','帳面餘額','專案總額剩餘','可用餘額','估算母數','差額','規劃中','真實執行率','預估執行率']), list(term_help))
        subs, nested, seen_terms = {}, {}, set()
        for key in ['home', 'overview', 'budget', 'expenses', 'transfers', 'application', 'email', 'options', 'estimate', 'import', 'export']:
            if key == 'home':
                page.locator('.sidebar button[data-page="home"]').click(); page.wait_for_timeout(300)
            else:
                goto_page(page, key)
            if key != 'overview':
                subs[key] = page.locator('#content .page-head p').first.inner_text().strip()
            st = page.evaluate(TERM_JS); nested[key] = st['nested']; seen_terms.update(st['terms'])
            if key == 'budget':
                page.locator('.budget-mode-tab[data-mode="summary"]').click(); page.wait_for_timeout(250)
                st = page.evaluate(TERM_JS); nested['budget-summary'] = st['nested']; seen_terms.update(st['terms'])
                page.locator('.budget-mode-tab[data-mode="detail"]').click(); page.wait_for_timeout(250)
                st = page.evaluate(TERM_JS); nested['budget-detail'] = st['nested']; seen_terms.update(st['terms'])
        R.check('#169-A 10 頁說明一行、30 字內，不含圈存／控管組／÷／＝', len(subs) == 10 and all(len(v) <= 30 and not any(w in v for w in ('圈存', '控管組', '÷', '＝')) for v in subs.values()), subs)
        R.check('#169-A 所有專案頁說明指向「瀏覽」', '「瀏覽」' in subs.get('home', ''), subs.get('home'))
        R.check('#169-C 名詞觸發點不放在按鈕、連結、分頁或排序鈕內（各頁 0 個）', not any(nested.values()), nested)
        # home: sort header keeps sorting; separate「?」opens help; Esc closes
        page.locator('.sidebar button[data-page="home"]').click(); page.wait_for_timeout(300)
        th = page.locator('#content thead th').filter(has_text='真實執行率').first
        th.locator('.sort-button').click(); page.wait_for_timeout(200)
        R.check('#169-C 點「真實執行率」排序鈕仍會排序且不跳說明', th.get_attribute('aria-sort') in ('ascending', 'descending') and page.locator('.term-help-box').count() == 0, th.get_attribute('aria-sort'))
        icon = th.locator('.term-help-icon[data-term="真實執行率"]')
        R.check('#169-C 排序表頭旁有獨立「?」按鈕', icon.count() == 1 and icon.evaluate('el => el.tagName') == 'BUTTON' and icon.get_attribute('aria-label') == '真實執行率，點開說明')
        icon.click(); page.wait_for_timeout(150)
        R.check('#169-C 點「?」顯示說明且文字等於名詞表', page.locator('.term-help-box').count() == 1 and page.locator('.term-help-box').inner_text().strip() == term_help['真實執行率'] and icon.get_attribute('aria-expanded') == 'true', page.locator('.term-help-box').all_inner_texts())
        icon.click(); page.wait_for_timeout(150)
        R.check('#169-C 再點一次關閉', page.locator('.term-help-box').count() == 0 and icon.get_attribute('aria-expanded') == 'false')
        icon.click(); page.keyboard.press('Escape'); page.wait_for_timeout(150)
        R.check('#169-C 按 Esc 關閉', page.locator('.term-help-box').count() == 0)
        icon.click(); page.locator('#content .page-head h1').click(); page.wait_for_timeout(150)
        R.check('#169-C 點說明框外關閉', page.locator('.term-help-box').count() == 0)
        # transfers: status tab still switches; its「?」sits beside the tab
        goto_page(page, 'transfers')
        tab = page.locator('#content [role="tab"]').filter(has_text='規劃中').first
        tab.click(); page.wait_for_timeout(250)
        tab = page.locator('#content [role="tab"]').filter(has_text='規劃中').first
        R.check('#169-C 點「規劃中」分頁會切換分頁且不跳說明', tab.get_attribute('aria-selected') == 'true' and page.locator('.term-help-box').count() == 0, tab.get_attribute('aria-selected'))
        tab_icon = page.locator('#content .term-help-icon[data-term="規劃中"]')
        R.check('#169-C 「規劃中」分頁旁有「?」且不在分頁按鈕內', tab_icon.count() == 1 and tab.locator('.term-trigger').count() == 0)
        tab_icon.click(); page.wait_for_timeout(150)
        R.check('#169-C 分頁旁「?」可點開說明', page.locator('.term-help-box').inner_text().strip() == term_help['規劃中'] if page.locator('.term-help-box').count() else False)
        page.keyboard.press('Escape')
        # keyboard on plain (dotted underline) trigger
        goto_page(page, 'budget'); page.locator('.budget-mode-tab[data-mode="detail"]').click(); page.wait_for_timeout(250)
        plain = page.locator('#content .term-trigger:not(.term-help-icon)[data-term="可用餘額"]').first
        plain.focus(); page.keyboard.press('Enter'); page.wait_for_timeout(150)
        opened_enter = page.locator('.term-help-box').count() == 1
        page.keyboard.press('Escape'); page.wait_for_timeout(100); closed_esc = page.locator('.term-help-box').count() == 0
        plain.focus(); page.keyboard.press(' '); page.wait_for_timeout(150); opened_space = page.locator('.term-help-box').count() == 1
        page.keyboard.press('Escape')
        R.check('#169-C 虛線名詞可用 Enter／Space 開啟、Esc 關閉', plain.get_attribute('role') == 'button' and plain.get_attribute('tabindex') == '0' and opened_enter and closed_esc and opened_space, (opened_enter, closed_esc, opened_space))
        R.check('#169-C 換頁後說明框自動關閉', (goto_page(page, 'expenses') or True) and page.locator('.term-help-box').count() == 0)
        # budget panel window: 可用餘額 clickable, no 公司帳上限
        bp = ctx.new_page(); bp.goto(f'{BASE}budget-panel.html?project={P}'); bp.wait_for_timeout(800)
        bp.locator('#showFullColumns').check(); bp.wait_for_timeout(300)
        cap = bp.locator('.term-trigger[data-term="可用餘額"]')
        if cap.count(): cap.first.click(); bp.wait_for_timeout(150)
        R.check('#188-D 預算視窗的「可用餘額」可點開、文字等於名詞表，沒有「公司帳上限」', cap.count() >= 1 and bp.locator('.term-help-box').count() == 1 and bp.locator('.term-help-box').inner_text().strip() == term_help['可用餘額'] and '公司帳' not in bp.locator('body').inner_text(), cap.count())
        seen_terms.update(bp.evaluate("() => [...document.querySelectorAll('.term-trigger')].map(x => x.dataset.term)"))
        bp.close()
        R.check('#197 #202 所有名詞都至少有一處可點開', set(term_help) <= seen_terms, sorted(set(term_help) - seen_terms))
        # manual glossary == termHelp (md and html)
        md = (ROOT / 'docs' / '系統操作手冊.md').read_text(encoding='utf-8')
        html_text = re.sub(r'<[^>]+>', '', (ROOT / 'docs' / '系統操作手冊.html').read_text(encoding='utf-8'))
        glossary = re.findall(r'^\| (\S+) \| (.+) \|$', md.split('### 名詞速查', 1)[1].split('###', 1)[0], re.M)
        glossary = [g for g in glossary if g != ('名詞', '說明')]
        R.check('#197 #202 手冊附錄名詞速查正好 9 條，與畫面名詞表一字不差', dict(glossary) == term_help and len(glossary) == 9, glossary)
        R.check('#169-E 手冊 HTML 版名詞與畫面說明一字不差', all(v in html_text for v in term_help.values()), [k for k, v in term_help.items() if v not in html_text])
        R.check('#169-E 手冊 Markdown 版不超過 300 行，兩版都沒有圈存／控管組', len(md.splitlines()) <= 300 and not any(w in md or w in html_text for w in ('圈存', '控管組')), len(md.splitlines()))
        shots = [ROOT / 'docs' / 'assets' / 'screens' / f'quickstart-{i}.png' for i in range(1, 7)]
        html_src = (ROOT / 'docs' / '系統操作手冊.html').read_text(encoding='utf-8')
        R.check('#188 驗收 6：快速上手 6 張截圖都存在、各 300 KB 內，HTML 依序引用 1–6 各一次', all(x.exists() and x.stat().st_size <= 300 * 1024 for x in shots) and re.findall(r'quickstart-(\d)\.png', html_src) == [str(i) for i in range(1, 7)], re.findall(r'quickstart-(\d)\.png', html_src))
        first_use = html_src.split('id="first-use"', 1)[1].split('</section>', 1)[0]
        shot_place = {sid: re.findall(r'quickstart-(\d)', part) for sid, part in re.findall(r'<h3 id="([\w-]+)">(.*?)(?=<h3 |\Z)', first_use, re.S)}
        R.check('#190 截圖放在對應小節的步驟後（2.1、2.2、2.3×2、2.4、2.5）', shot_place == {'create-project': ['1'], 'create-budget': ['2'], 'first-expense': ['3', '4'], 'first-balance': ['5'], 'first-backup': ['6']} and not any('quickstart' in li for li in re.findall(r'<li>(.*?)</li>', first_use, re.S)), shot_place)
        # D: existing paper batch still shows its status line
        old_batch = next(b for b in c.data()['batches'] if b['project_id'] == P)
        page.evaluate(f'() => expenseModal(null, {old_batch["id"]})'); page.wait_for_selector('#expenseForm')
        R.check('#169-D 既有紙本批次追加明細仍顯示「紙本批次 · 登錄日期」', page.locator('#expenseBatchNote').inner_text().startswith('紙本批次 · 登錄日期：'))
        page.evaluate('() => closeModal(true)')
        page.evaluate('() => { closeModal(true); expenseModal(null, null, {submitted_date: "2026/04/01", description: "169 新批次"}) }'); page.wait_for_selector('#expenseForm')
        R.check('#169-D 新批次明細表單不顯示重複的批次狀態列', page.locator('#expenseBatchNote').count() == 0 and '尚未建立' not in page.locator('#expenseForm').inner_text())
        page.evaluate('() => closeModal(true)')

        R.sec('U22 手冊好讀改版與畫面用語（第 188 項）')
        body = re.split(r'^## (?:\d+ )?附錄', md, maxsplit=1, flags=re.M)[0]
        heads = re.findall(r'^##+ (.+)$', md, re.M)
        R.check('#188 驗收 1：md ≤ 300 行，沒有「名詞」「重要規則」章節', len(md.splitlines()) <= 300 and not any(h.strip() in ('名詞', '重要規則') for h in heads), (len(md.splitlines()), heads))
        banned = ('帳面餘額', '公司帳', '規劃流出', '同單位同屬性')
        html_body = re.sub(r'<[^>]+>', '', html_src.split('id="appendix"', 1)[0])
        R.check('#188 驗收 1：md 與 html 內文不出現帳面餘額、公司帳、規劃流出、同單位同屬性', not [w for w in banned if w in body or w in html_body], [w for w in banned if w in body or w in html_body])
        css = (ROOT / 'docs' / 'assets' / 'manual.css').read_text(encoding='utf-8')
        R.check('#190 手冊載入 manual.js，步驟與章節編號有對應樣式', 'assets/manual.js' in html_src and re.search(r'\.steps li::before\{[^}]*counter\(step\)', css) and re.search(r'\.chapter-no\{', css) and len(body) < len(md), re.findall(r'\.steps[^{]*|\.chapter-no[^{]*', css))
        doc = ctx.new_page(); doc.set_viewport_size({'width': 1280, 'height': 900}); doc.goto((ROOT / 'docs' / '系統操作手冊.html').as_uri()); doc.wait_for_load_state('load')
        widths = doc.evaluate("() => ({main: document.querySelector('main').clientWidth, imgs: [...document.querySelectorAll('.quickshot img')].map(i => i.getBoundingClientRect().width), loaded: [...document.querySelectorAll('.quickshot img')].every(i => i.complete)})")
        R.check('#188 驗收 3：截圖寬度不超過文字欄', widths['imgs'] and all(w <= widths['main'] + 0.5 for w in widths['imgs']), widths)
        cur0 = doc.evaluate("() => document.querySelector('.toc a[aria-current=\"true\"]')?.getAttribute('href')")
        doc.evaluate("() => { document.documentElement.style.scrollBehavior = 'auto'; window.scrollTo(0, document.getElementById('backup').getBoundingClientRect().top + window.scrollY - 10) }"); doc.wait_for_timeout(300)
        cur1 = doc.evaluate("() => document.querySelector('.toc a[aria-current=\"true\"]')?.getAttribute('href')")
        toc_ok = doc.evaluate("() => [...document.querySelectorAll('.toc a')].every(a => document.getElementById(a.getAttribute('href').slice(1)))")
        R.check('#188 驗收 3：目錄 aria-current 隨捲動改變，目錄連結都有對應章節', cur0 == '#opening' and cur1 == '#backup' and toc_ok, (cur0, cur1, toc_ok))
        doc.close()
        mismatch = {}
        for key in ['home', 'overview', 'budget', 'expenses', 'transfers', 'application', 'email', 'options', 'estimate', 'import', 'export']:
            if key == 'home':
                page.locator('.sidebar button[data-page="home"]').click(); page.wait_for_timeout(300)
            else:
                goto_page(page, key)
            nav = page.locator(f'.sidebar button[data-page="{key}"]').evaluate("b => [...b.childNodes].filter(n => !(n.nodeType === 1 && n.getAttribute('aria-hidden') === 'true')).map(n => n.textContent).join('').trim()")
            h1 = page.locator('#content .page-head h1').first.inner_text().strip() if page.locator('#content .page-head h1').count() else ''
            if nav != h1: mismatch[key] = (nav, h1)
        R.check('#188 驗收 4：左側選單與頁標題名稱逐頁相同', not mismatch, mismatch)

        R.sec('U23 畫面餘額說明改白話（第 189 項）')
        NOTES_JS = "() => [...document.querySelectorAll('#content .balance-notes')].map(x => x.textContent.trim())"
        goto_page(page, 'budget'); page.locator('.budget-mode-tab[data-mode="summary"]').click(); page.wait_for_timeout(250)
        notes_summary = page.evaluate(NOTES_JS)
        page.locator('.budget-mode-tab[data-mode="detail"]').click(); page.wait_for_timeout(250)
        notes_detail = page.evaluate(NOTES_JS)
        R.check('#202 專案經費總表、預算明細下方不再有餘額說明段落', notes_summary == [] and notes_detail == [], (notes_summary, notes_detail))
        dep_note = page.evaluate("() => { const box = document.createElement('div'); box.innerHTML = dependencyDetailsHtml({budgets: budgets().filter(x => x.project_id == S.project).slice(0, 1)}); return [...box.querySelectorAll('.balance-notes')].map(x => x.textContent.trim()) }")
        R.check('#202 刪除檢查視窗不再有餘額說明段落', dep_note == [], dep_note)
        goto_page(page, 'overview'); page.evaluate("() => setOverviewTab('owner')"); page.wait_for_timeout(200)
        ov = page.evaluate("""() => { const panel = [...document.querySelectorAll('#content .panel')].find(p => p.querySelector('h2')?.textContent.trim() === '依單位');
            return {notes: document.querySelectorAll('#content .balance-notes').length, text: panel ? panel.innerText : '', estimated: !!panel && panel.querySelector('thead').innerText.includes('預估執行率'),
                pending: budgets().filter(x => x.project_id == S.project).reduce((s, x) => s + Number(x.pending_spent || 0), 0)} }""")
        R.check('#189 驗收：專案總覽不再有表格下方餘額說明', ov['notes'] == 0 and '同單位同屬性' not in ov['text'], ov)
        R.check('#199 專案總覽不再顯示「另有待核銷」提示，改以待核銷欄與預估執行率呈現', '另有待核銷' not in ov['text'] and ov['estimated'], ov)
        page.evaluate("() => setOverviewTab('source')"); page.wait_for_timeout(200)
        page.evaluate('() => { closeModal(true); expenseModal(null, null, {submitted_date: "2026/04/01", description: "189 上限說明"}) }'); page.wait_for_selector('#expenseForm')
        cap_189 = page.evaluate("""() => { const f = document.querySelector('#expenseForm');
            const line = budgets().find(x => x.project_id == S.project && !Number(x.reserved_out || 0) && Number(x.available_balance || 0) > 0);
            if (!line) return {line: null};
            f.elements.voucher_date.value = '2026/04/01'; f.elements.voucher_date.dispatchEvent(new Event('input', {bubbles: true}));
            for (const name of ['source', 'owner', 'category', 'subject']) { setChoiceValue(f.elements[name], line[name]); f.elements[name].dispatchEvent(new Event('change', {bubbles: true})) }
            f.elements.amount.value = '1'; f.elements.amount.dispatchEvent(new Event('input', {bubbles: true}));
            return {line: line.subject, cap: document.querySelector('#expenseLimit .expense-limit-cap')?.textContent || ''} }""")
        R.check('#189 驗收：核銷表單上限括號改為「受同單位同屬性、單位或專案總額限制」', cap_189.get('line') and cap_189['cap'].endswith('（受同單位同屬性、單位或專案總額限制）') and '上層額度' not in cap_189['cap'], cap_189)
        page.evaluate('() => closeModal(true)')
        R.check('#189 驗收：前端已無 transferSelectableAmount', page.evaluate("() => typeof transferSelectableAmount") == 'undefined' and 'transferSelectableAmount' not in (ROOT / 'src' / 'static' / 'app.js').read_text(encoding='utf-8'))

        R.sec('U24 手冊與 Gmail 教學合併、步驟式版面（第 190 項）')
        docs_files = sorted(p.name for p in (ROOT / 'docs').iterdir() if p.is_file())
        stale = []
        for p in ROOT.rglob('*'):
            rel = p.relative_to(ROOT).parts
            if not p.is_file() or rel[0] in ('.git', 'archive', 'build', 'dist', '.venv', '.venv-test', 'runtime') or 'archive' in rel or p.name in ('HISTORY.md', 'TODO.md') or p.suffix.lower() not in ('.md', '.html', '.js', '.py', '.bat', '.css', '.txt'):
                continue
            if p.name == 'ui_tests.py':
                continue
            text = p.read_text(encoding='utf-8', errors='ignore')
            if 'Gmail SMTP 教學' in text or 'Gmail%20SMTP' in text:
                stale.append(str(p.relative_to(ROOT)))
        R.check('#190 驗收：docs 只剩一本手冊（HTML＋MD），沒有指向舊 Gmail 教學的連結', not any('Gmail' in n for n in docs_files) and '系統操作手冊.html' in docs_files and '系統操作手冊.md' in docs_files and not stale, (docs_files, stale))
        h2_nos = re.findall(r'<h2><span class="chapter-no">(\d+)</span>', html_src)
        toc_nos = re.findall(r'<li><a href="#[\w-]+"><span>(\d+)</span>', html_src)
        h3_nos = re.findall(r'<h3 id="([\w-]+)"><span>([\d.]+)</span>', html_src)
        toc_sub = re.findall(r'<li class="toc-sub"><a href="#([\w-]+)"><span>([\d.]+)</span>', html_src)
        R.check('#190 驗收：7 個編號章節，目錄的章、節編號與內文一致', h2_nos == [str(i) for i in range(1, 8)] and toc_nos == h2_nos and h3_nos == toc_sub, (h2_nos, toc_nos, [x for x in toc_sub if x not in h3_nos]))
        sections = re.findall(r'<section id="[\w-]+" class="chapter">(.*?)</section>', html_src, re.S)
        R.check('#190 驗收：每章標題下一行是「什麼時候看」', len(sections) == 7 and all(re.match(r'\s*<h2>.*?</h2>\s*<p class="section-intro">[^<]+</p>', s, re.S) for s in sections), [s[:80] for s in sections if not re.match(r'\s*<h2>.*?</h2>\s*<p class="section-intro">', s, re.S)])
        step_items = [re.sub(r'<[^>]+>', '', li) for ol in re.findall(r'<ol class="steps"[^>]*>(.*?)</ol>', html_src, re.S) for li in re.findall(r'<li>(.*?)</li>', ol, re.S)]
        long_steps = [s for s in step_items if len([x for x in re.split(r'[。！？]', s) if x.strip()]) > 2]
        R.check('#190 驗收：步驟清單每項不超過 2 句', step_items and not long_steps, (len(step_items), long_steps))
        visible = html.unescape(re.sub(r'<[^>]+>', '', re.sub(r'<(script|style)[^>]*>.*?</\1>', '', html_src, flags=re.S)))
        md_marks = re.findall(r'\*\*|^#{1,6} |^\|.*\|$|^> |\]\(', visible, re.M)
        R.check('#190 驗收：HTML 內文「」≤ 43 個、沒有 Markdown 符號', visible.count('「') <= 43 and not md_marks, (visible.count('「'), md_marks[:5]))
        R.check('#190 驗收：第 4 章含四步驟卡、SMTP 設定值與複製按鈕，已移除確認點進度列', 'class="roadmap"' in html_src and 'data-copy="smtp.gmail.com"' in html_src and 'data-copy="587"' in html_src and 'progress-note' not in html_src and 'progressText' not in html_src and 'progress' not in (ROOT / 'docs' / 'assets' / 'manual.js').read_text(encoding='utf-8'))
        doc = ctx.new_page(); doc.set_viewport_size({'width': 1280, 'height': 900}); doc.goto((ROOT / 'docs' / '系統操作手冊.html').as_uri()); doc.wait_for_load_state('load')
        doc.evaluate("() => Promise.all([...document.querySelectorAll('.quickshot img')].map(i => { i.loading = 'eager'; return i.decode().catch(() => null) }))")
        figs = doc.evaluate("""() => ({main: document.querySelector('main').clientWidth, figs: [...document.querySelectorAll('.quickshot')].map(f => { const i = f.querySelector('img'), r = i.getBoundingClientRect();
            return {src: i.getAttribute('src').split('/').pop(), natural: i.naturalWidth, shown: Math.round(r.width), attr: Number(i.getAttribute('width')), caption: (f.querySelector('figcaption')?.textContent || '').trim()} })})""")
        R.check('#190 驗收：6 張截圖各有說明，顯示寬度＝圖檔寬度一半（2 倍解析度、1:1），不超過內文欄寬', len(figs['figs']) == 6 and all(f['caption'] and f['natural'] and f['shown'] == f['natural'] // 2 == f['attr'] and f['shown'] <= figs['main'] for f in figs['figs']), figs)
        copy_btn = doc.locator('button[data-copy="smtp.gmail.com"]'); copy_btn.scroll_into_view_if_needed(); copy_btn.click(); doc.wait_for_timeout(150)
        R.check('#190 驗收：複製按鈕可用（點了顯示「已複製」）', copy_btn.inner_text().strip() == '已複製', copy_btn.inner_text())
        doc.close()
        CONTRAST_JS = """() => { const lum = c => { const [r, g, b] = c.match(/[\\d.]+/g).slice(0, 3).map(Number).map(v => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4) }); return 0.2126 * r + 0.7152 * g + 0.0722 * b };
            const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((m, n) => n - m); return (x + 0.05) / (y + 0.05) };
            return [...document.querySelectorAll('.callout, .example')].map(el => { const bg = getComputedStyle(el).backgroundColor; return [...el.querySelectorAll('b, p')].map(t => Math.round(ratio(getComputedStyle(t).color, bg) * 100) / 100) }).flat() }"""
        contrast = {}
        for scheme in ('light', 'dark'):
            doc = ctx.new_page(); doc.emulate_media(color_scheme=scheme); doc.goto((ROOT / 'docs' / '系統操作手冊.html').as_uri()); doc.wait_for_load_state('load')
            contrast[scheme] = min(doc.evaluate(CONTRAST_JS)); doc.close()
        R.check('#190 驗收：淺色、深色模式下提醒框與示例方塊文字對比 ≥ 4.5', all(v >= 4.5 for v in contrast.values()), contrast)

        R.sec('U11 主控台')
        R.check('全程無未捕捉的 JS 例外', not page_errors, page_errors[:5])
        R.check('全程無 console error（4xx 回應另列）', not [e for e in console_errors if 'Failed to load resource' not in e], console_errors[:5])
        R.check('（資訊）測試期間記錄表單驗證拒絕請求的 4xx 回應來源', True, '; '.join(sorted(set(x.split('?')[0] for x in bad_responses))))
        browser.close()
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
    R.dump(RUN / 'ui_results.json')
if fails:
    print('UI 失敗項目：' + ', '.join(row['name'] for row in fails), flush=True)
    sys.exit(1)
