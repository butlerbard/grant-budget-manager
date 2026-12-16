# E2E 固定回歸測試

這組測試涵蓋專案、預算、核銷、流用、匯入匯出、Email 流程及主要瀏覽器操作。API 測試共 639 項；Edge 瀏覽器測試共 455 項。測試不使用或修改正式 `data/經費管理.db`，不會寄出真實郵件：每次執行都以 `tempfile.mkdtemp()` 在 repo 外建立隔離資料庫、假 SMTP 郵件、截圖及下載資料夾，測試完成後比對正式資料庫 SHA-256。正式資料庫不存在時會略過雜湊比對。

## Windows 安裝

在 repo 根目錄以 PowerShell 執行下列命令，建立獨立的 `.venv-test`，不會安裝到產品 `.venv`：

```powershell
py -3 -m venv .venv-test
.\.venv-test\Scripts\python.exe -m pip install -r tests\requirements-test.txt
```

瀏覽器測試使用電腦已安裝的 Microsoft Edge（Playwright `channel="msedge"`），不需執行 `playwright install`。執行完整回歸測試：

```powershell
.\.venv-test\Scripts\python.exe tests\e2e\run_all.py
```

只跑 API（不需 Edge 瀏覽器）：

```powershell
.\.venv-test\Scripts\python.exe tests\e2e\run_all.py --api-only
```

通過時回傳結束代碼 0，並清理 repo 外的暫存測試產物；任一測試失敗會回傳非 0、列出失敗項目並保留資料庫、日誌、截圖與下載檔供診斷。若希望通過時也保留測試產物，可加上 `--keep-artifacts`。伺服器與假 SMTP 每次都選用可用的臨時連接埠，不會固定占用系統預設的 8765 或其他應用程式連接埠。

## 測試檔案

- `api_tests.py`：直接呼叫本機隔離伺服器 API，並檢查 SQLite 計算、匯入匯出與假 SMTP 結果。
- `ui_tests.py`：以 Playwright 驅動無頭 Edge，檢查頁面、表單、匯出、假郵件與響應式行為。
- `harness.py`、`launch.py`、`fake_smtp.py`：共用 HTTP client、路徑安全檢查、隔離伺服器及只收件的假 SMTP。
- `run_all.py`：依序執行 API 與 UI 測試；`--api-only` 可略過瀏覽器測試。
- `manual_screenshots.py`：以隔離資料庫與範例資料重新產生操作手冊 HTML 版「快速上手」的 6 張截圖（`docs/assets/screens/`）：只截紅框附近、寬度不超過 640px，以 2 倍解析度輸出，並自動回填 HTML 各圖的 `width`／`height`；截圖中的暫存路徑會換成示意路徑。畫面改版後執行 `.\.venv-test\Scripts\python.exe tests\e2e\manual_screenshots.py`。

測試資料使用合成資料及 `docs/archive/test data/` 的固定匯入情境。執行應由 repo 根目錄開始，測試不會改動產品程式的資料庫路徑或其他產品行為。

## 單元測試（tests/unit，第 204 項）

不開伺服器與瀏覽器，直接呼叫 `app.apply_action` 與 `src/ledger.py`；每個測試複製一份空白基礎資料庫（repo 外暫存區），互不依賴，約 1 秒跑完。

```powershell
.\.venv-test\Scripts\python.exe -m unittest discover -s tests\unit            # 全部
.\.venv-test\Scripts\python.exe -m unittest discover -s tests\unit -k transfer # 只跑流用相關
```

測試名稱即功能標籤：amount、balance、expense、transfer、planned、future。執行時機：修改中先跑單元測試與相關標籤；commit 前仍完整跑一次 E2E。

