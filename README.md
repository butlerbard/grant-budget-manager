# 專案經費管理系統

單機、單人使用的經費管理工具，使用 Python、SQLite 與本機瀏覽器介面，管理專案預算、核銷、經費流用、報表及 Email報表。

下載免安裝版壓縮檔、解壓縮，雙擊「啟動經費管理.bat」即可使用，不需先安裝 Python。

## 快速開始

- **免安裝版**：從[這裡下載最新版](https://github.com/butlerbard/grant-budget-manager/releases/latest)「免安裝版」壓縮檔，解壓縮後進入「經費管理系統」資料夾，雙擊「啟動經費管理.bat」。PDF 與 Email 元件已內建。若 Windows 擋下，先在壓縮檔上按右鍵選「內容」，勾選「解除封鎖」，再解壓縮。
- **更新**：下載新版壓縮檔，將「經費管理系統」資料夾解壓縮覆蓋舊資料夾。壓縮檔不含 `data\`，原有資料會保留；啟動時會依資料庫版本自動備份並升級。更新前仍建議自行下載資料庫備份。
- **Windows 擋下時**：先在下載的壓縮檔按右鍵選「內容」，勾選「解除封鎖」並按「確定」，再解壓縮。
- **啟動與停止**：系統會開啟本機瀏覽器；關閉啟動程式的命令視窗即可停止服務。

### 原始碼版

從原始碼使用時，Windows 電腦需安裝 Python 3.8 或更新版本。雙擊「啟動經費管理.bat」會建立專用 `.venv` 環境；PDF 匯出／附件及 Email 寄送所需套件可透過 `Install-optional-packages.bat` 安裝。詳見[開發維護參考](https://github.com/butlerbard/grant-budget-manager/blob/main/SYSTEM_REFERENCE.md#系統需求與啟動)。

## 初次使用

1. 在「所有專案」頁按「＋ 新增專案」建立專案；系統會建立預設的經費類別與經費屬性。
2. 匯入預算，或在「專案經費」逐筆新增預算；單位、預算科目等選項可在新增預算的下拉選單直接新增，匯入時也會一併建立。選項建錯或要大量處理時，到「選項資料」頁。
3. 到「專案經費」核對總表或預算明細，再開始登錄核銷與流用。

## 功能

專案與預算管理、核銷與經費流用、專案總覽及補充保費估算、預算／核銷／流用資料匯入、Excel／Markdown／PDF 報表、Email報表，以及資料庫備份與還原。

## 文件

- [系統操作手冊](docs/系統操作手冊.html)：各功能的操作步驟、Email 寄送設定與出錯補救。[Markdown 版](docs/系統操作手冊.md)供 AI 工具讀取，內容較完整。
- [開發維護參考](https://github.com/butlerbard/grant-budget-manager/blob/main/SYSTEM_REFERENCE.md)：詳細欄位、匯入匯出規則、業務行為與邊界情況。
- [產品規格](https://github.com/butlerbard/grant-budget-manager/blob/main/PRODUCT_SPEC.md)：產品目標、功能範圍與帳務規則的設計理由。
- [介面規範](https://github.com/butlerbard/grant-budget-manager/blob/main/UI_DESIGN_RULES.md)：畫面樣式與互動規則，修改畫面時參考。
- [測試說明](https://github.com/butlerbard/grant-budget-manager/blob/main/tests/e2e/README.md)：單元測試與完整流程測試的執行方式；修改程式後可用來確認沒有改壞。

開發維護參考、產品規格、介面規範與測試只在 GitHub 原始碼中提供，免安裝版壓縮檔不含這些檔案。

## 資料提醒

- 資料庫位於 `data/經費管理.db`。
- 系統每天第一次啟動，以及匯入、刪除、還原等操作前，會自動備份到 `data/備份/`；但自動備份和資料庫在同一顆硬碟，請定期用「資料與備份」→「下載資料庫備份」另存到其他位置。
- 還原會完整取代目前資料。
- Email 寄件密碼不隨備份移動，換電腦後需重新輸入。
- 系統運作時不要用其他程式直接修改資料庫。

## 授權

本系統採 [MIT ＋ Commons Clause](LICENSE) 授權：可免費使用、修改、轉送，個人、學校、機關、公司內部使用皆可；不得販售本系統，或以本系統為主要價值收費提供產品或服務。本系統依現狀提供，不提供任何保證，報表送出前請自行核對。

資料只存在使用者電腦的資料庫，不會傳給開發者。最新版本請見 [Releases](https://github.com/butlerbard/grant-budget-manager/releases)，問題回報請用 [Issues](https://github.com/butlerbard/grant-budget-manager/issues)。
