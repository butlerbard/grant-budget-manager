"""Generate the six quick-start illustrations with isolated sample data.

Run only during the approved E2E stage. No production database is opened.
"""
import io
import os
import tempfile
from datetime import date, timedelta
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

RUN = tempfile.TemporaryDirectory(prefix='manual-screens-', ignore_cleanup_errors=True)
os.environ['E2E_RUN_DIR'] = RUN.name
from harness import Client, Server, database_sha256, find_free_port  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'docs' / 'assets' / 'screens'


MAX_W = 640   # 手冊內文欄寬約 680px，截圖以畫面 1:1 顯示，不得超過欄寬
SCALE = 2     # 2 倍解析度，字在高解析螢幕上也清楚
SIZES = {}


def capture(page, number, target, highlight, offset='4px', above=150, below=110):
    """Outline the action and crop only the area around it (CSS px ≤ MAX_W), at 2x resolution.

    `target` limits the crop (e.g. the modal); `highlight` gets the red outline.
    """
    target = page.locator(target).first if isinstance(target, str) else target.first
    highlight = page.locator(highlight).first if isinstance(highlight, str) else highlight.first
    highlight.wait_for(state='visible')
    highlight.scroll_into_view_if_needed()
    page.mouse.move(0, 0)  # 避免滑鼠停在按鈕上，截到懸停樣式
    highlight.evaluate("(el, offset) => { el.dataset.manualOutline = el.style.outline; el.style.outline = '4px solid #d71920'; el.style.outlineOffset = offset }", offset)
    t, h = target.bounding_box(), highlight.bounding_box()
    w = min(t['width'], MAX_W)
    x = min(max(h['x'] + h['width'] / 2 - w / 2, t['x']), t['x'] + t['width'] - w)
    top = t['y'] if h['y'] - t['y'] <= above + 60 else h['y'] - above   # 靠近上緣時連標題一起截
    bottom = t['y'] + t['height'] if t['y'] + t['height'] - (h['y'] + h['height']) <= below + 60 else h['y'] + h['height'] + below
    clip = {'x': round(x), 'y': round(top), 'width': round(w), 'height': round(bottom - top)}
    raw = page.screenshot(clip=clip, animations='disabled')
    highlight.evaluate("el => { el.style.outline = el.dataset.manualOutline || ''; el.style.outlineOffset = ''; delete el.dataset.manualOutline }")
    image = Image.open(io.BytesIO(raw)).convert('RGB')
    path = OUT / f'quickstart-{number}.png'
    for colors in (128, 64, 32):
        image.quantize(colors=colors).save(path, format='PNG', optimize=True)
        if path.stat().st_size <= 300 * 1024:
            break
    if path.stat().st_size > 300 * 1024:
        raise RuntimeError(f'{path.name} exceeds 300 KB; crop the target further')
    SIZES[number] = (image.width // SCALE, image.height // SCALE)


def write_sizes():
    """Back-fill width/height (CSS px = image px / 2) on each <img> in the HTML manual."""
    import re
    manual = ROOT / 'docs' / '系統操作手冊.html'
    text = manual.read_bytes().decode('utf-8')
    for number, (w, h) in SIZES.items():
        pattern = re.compile(r'<img src="assets/screens/quickstart-%d\.png"(?: width="\d+" height="\d+")?' % number)
        text, n = pattern.subn(f'<img src="assets/screens/quickstart-{number}.png" width="{w}" height="{h}"', text)
        if n != 1:
            raise RuntimeError(f'quickstart-{number}.png should appear once in the manual, found {n}')
    manual.write_bytes(text.encode('utf-8'))


def main():
    before = database_sha256()
    OUT.mkdir(parents=True, exist_ok=True)
    port = find_free_port()
    server = Server(Path(RUN.name) / 'manual.db', port).start()
    try:
        client = Client(port)
        today = date.today()
        start = (today - timedelta(days=30)).strftime('%Y/%m/%d')
        end = (today + timedelta(days=365)).strftime('%Y/%m/%d')
        client.act('project_save', data=dict(name='範例專案', code='MANUAL-169', start_date=start, end_date=end, total_budget=100000))
        pid = client.project('MANUAL-169')['id']
        client.act('reference_save_many', project_id=pid, kind='owner', values=['行政組'])
        client.act('reference_save_many', project_id=pid, kind='subject', values=['文具用品'])
        client.act('budget_save', data=dict(project_id=pid, source='補助款', owner='行政組', category='業務費', subject='文具用品', initial=30000))
        client.act('expense_save', data=dict(project_id=pid, source='補助款', owner='行政組', category='業務費', subject='文具用品', amount=1200, voucher_date=start, new_batch={'submitted_date': start, 'description': '範例收據'}))
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel='msedge', headless=True)
            context = browser.new_context(viewport={'width': 1280, 'height': 900}, device_scale_factor=SCALE, locale='zh-TW')
            page = context.new_page()
            page.goto(f'http://127.0.0.1:{port}/')
            page.locator('#systemGuard').wait_for(state='hidden')
            button = lambda name: page.get_by_role('button', name=name, exact=True)
            capture(page, 1, '#content', button('＋ 新增專案'), above=70)
            page.evaluate(f'browseProject({pid})')
            page.wait_for_timeout(500)
            page.locator('.sidebar [data-page="budget"]').click()
            button('＋ 新增預算').first.click()
            page.wait_for_selector('#modalRoot .modal')
            capture(page, 2, '#modalRoot .modal', '#budgetForm .field:has([name="owner"])')
            page.evaluate('closeModal(true)')
            page.locator('.sidebar [data-page="expenses"]').click()
            button('＋ 新增核銷批次').first.click()
            page.wait_for_selector('#modalRoot .modal')
            capture(page, 3, '#modalRoot .modal', '#batchForm [name="submitted_date"]', below=150)
            page.locator('#saveModal').click()
            page.wait_for_selector('#expenseForm')
            page.evaluate('''() => { const f = document.querySelector('#expenseForm');
                for (const [name, value] of [['source', '補助款'], ['owner', '行政組'], ['category', '業務費'], ['subject', '文具用品']]) {
                    setChoiceValue(f.elements[name], value);
                    f.elements[name].dispatchEvent(new Event('change', { bubbles: true }));
                }
                f.elements.amount.value = '1200';
                f.elements.amount.dispatchEvent(new Event('input', { bubbles: true }));
            }''')
            capture(page, 4, '#modalRoot .modal', '#expenseLimit .expense-limit-cap', above=110, below=22)
            page.evaluate('closeModal(true)')
            page.locator('.sidebar [data-page="budget"]').click()
            page.locator('.budget-mode-tab[data-mode="detail"]').click()
            page.locator('.budget-mode-tab[data-mode="detail"].active[aria-selected="true"]').wait_for(state='visible')
            page.wait_for_timeout(250)
            # 表頭是 sticky，外框畫在格子內側才不會被裁掉。
            capture(page, 5, '#content .budget-table-panel', page.locator('#content .budget-table-panel th').filter(has_text='可用餘額'), offset='-4px')
            page.locator('#autoBackupButton').click()
            page.wait_for_selector('#modalRoot .modal')
            # 截圖會隨手冊發給其他人：把暫存路徑（含 Windows 使用者名稱）換成示意路徑。
            page.evaluate('''([tmp, shown]) => { const walker = document.createTreeWalker(document.querySelector('#modalRoot'), NodeFilter.SHOW_TEXT);
                while (walker.nextNode()) { const n = walker.currentNode; if (n.nodeValue.includes(tmp)) n.nodeValue = n.nodeValue.split(tmp).join(shown).replace('manual.db', '經費管理.db') } }''', [RUN.name, r'C:\經費管理系統\data'])
            capture(page, 6, '#modalRoot .modal', '#modalRoot a[href="/api/backup"]', below=70)
            browser.close()
        write_sizes()
    finally:
        server.stop()
        RUN.cleanup()
    if database_sha256() != before:
        raise RuntimeError('Production database hash changed')


if __name__ == '__main__':
    main()
