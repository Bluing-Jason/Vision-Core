# VisionCore 中英文介面更新

日期：2026-10-08。

後續「英文事件內容」更新已加入事件名稱及可選 AI 敘述翻譯，見 UPDATE_EVENT_ENGLISH.md；請使用最新更新包。下文仍是前一版介面更新的範圍記錄，不要以舊包覆蓋後續新增功能。

主介面及現場值班屏右上角新增「繁體中文／English」切換。預設繁體中文，選擇會記在目前瀏覽器；重載後沿用，同一來源的其他分頁也會同步。

涵蓋登入、導覽、概覽、事件篩選及詳情、設備及鏡頭管理、現場機同步、客戶與用戶、密碼、Email／Telegram 設定與發送紀錄、值班屏狀態，以及平台已知的錯誤提示。

切換時原位更新界面文字，保留未儲存欄位、密碼輸入、收件人清單、事件選取、播放器及倒數。客戶／場地／設備／鏡頭名稱、事件類型、AI 描述、用戶備註和原始接收資料保留原文。語言設定不寫入客戶資料或通知設定。

原廠 iframe 播放器本身的文字由供應商控制。現有 Email／Telegram 發送內容沿用原版；本次是界面語言更新。未知的供應商錯誤或原始技術診斷可能保留來源文字。

## 更新檔案

只需以下四個檔案，ZIP 根目錄直接為 app/、static/，不要多套一層資料夾：

- app/main.py
- static/index.html
- static/wall.html
- static/i18n.js（新增）

main.py 只新增 /i18n.js 本地靜態資源路由；翻譯不使用 CDN 或外部服務。依賴與資料庫 schema 沒有改動。

## 更新及重啟

在既有通知版 VisionCore 上更新；先把更新 ZIP 上傳至 /root/VisionCore。

```bash
cd /root/VisionCore
sudo systemctl stop aiep
backup_dir="ui-backup-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$backup_dir/app" "$backup_dir/static"
cp app/main.py "$backup_dir/app/"
cp static/index.html static/wall.html "$backup_dir/static/"
if [ -f static/i18n.js ]; then cp static/i18n.js "$backup_dir/static/"; fi
unzip -o VisionCore_Bilingual_UI_Update_20261008.zip -d /root/VisionCore
sudo systemctl restart aiep
sudo systemctl status aiep --no-pager -l
curl -I http://127.0.0.1:8700/i18n.js
```

確認翻譯資源回應 HTTP 200；瀏覽器按 Ctrl+F5，右上角選 English。不要覆蓋原機 config.yaml 或 data/。本次未連線或部署 VPS。

回滾時還原此次備份的 main.py、index.html、wall.html，若備份有 i18n.js 也還原，再重啟 aiep。舊版本沒有引用新增 i18n.js 時，可保留該未被使用的檔案。

## 本機驗證

20 組離線 Chrome 瀏覽器回歸涵蓋語言選擇、重載記憶、主介面動態頁面、通知設定保存內容、未儲存表單及密碼、事件選取、原廠 iframe 及計時器保留、手機布局、值班屏事件／靜音／待機畫面、localStorage 不可用時降級，以及與翻譯鍵相同的業務原文不被誤譯。所有 API 使用本機模擬資料，禁止外網請求，沒有發送真實通知。

已核對 Python／JavaScript 語法和實際 FastAPI /i18n.js 回應。通知、事件和權限邏輯沒有改動；交接時已記錄的 Windows 原測試暫存檔清理問題仍以 LOCAL_HANDOFF_REVIEW.md 為準。

## 開發維護

static/i18n.js 是完整獨立的部署檔。tools/ui_translation_catalog.json 保存翻譯鍵，tools/i18n_runtime.js 保存共享翻譯實作。tools/build_ui_i18n.cjs 是本次遷移工具，讀取 tools/i18n-build/index.source.html 的接手原稿；後續若直接修改主介面，不可不經核對就以舊原稿重建，避免覆蓋新功能。

瀏覽器回歸：node tools/test_ui_i18n.cjs。需要本機 Playwright／Chrome，測試檔與 tools/i18n-build、截圖和 .venv 均不放入部署 ZIP。
