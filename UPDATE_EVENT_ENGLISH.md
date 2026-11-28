# VisionCore 英文事件內容更新

日期：2026-10-08。適用於交接包的通知版及本機中英文介面版。

英文介面現在可顯示事件名稱及 AI 敘述的英文版本，涵蓋概覽、事件列表／詳情及值班屏。切回中文即恢復來源內容；詳情提供「View original text」。客戶、鏡頭、設備、用戶名稱及人工備註沿用原文。

事件名稱先採用資料庫 event_types.label_en，再採用已知類型對照，包括截圖中的 Unusual monkey feeding（異常投喂馬騮）和 Improper ladder/platform use（不正當使用梯臺）。未知中文類型與每次不同的 AI 敘述需要真正的全文翻譯服務，不能依標題套用固定句子。

## 尚需設定的翻譯來源

程式已加入可選的 OpenAI 相容 Chat Completions 翻譯服務。預設關閉；既有設定無須變更也能正常運作。未啟用時，已知事件名稱可顯示英文，中文敘述旁會顯示 English translation unavailable。這不是已完成的英文翻譯，也不會自行把事件送到外部服務。

要自動翻譯敘述，需選定服務及模型，並在原有 config.yaml **加入**以下段落，不能以範本覆蓋整份生產設定：

```yaml
translation:
  enabled: true
  endpoint: "https://YOUR-SERVICE/v1/chat/completions"
  model: "YOUR-MODEL"
  api_key_env: "VISIONCORE_TRANSLATION_API_KEY"
  timeout_seconds: 30
  retry_seconds: 300
```

endpoint 必須是完整的 /chat/completions HTTPS URL；也接受 http://127.0.0.1:PORT/v1/chat/completions 或 localhost 的本機模型服務。模型需支援 messages 及 response_format: {type: json_object}。請依供應商確認模型、權限、收費及 JSON 支援；程式沒有指定模型或內附模型。格式依據 [OpenAI 官方 API 文件](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create)，相容服务仍需實際驗證。

金鑰只由服務程序的環境變數讀取，不放入 config.yaml、瀏覽器或資料庫。Linux systemd 可設定受限的環境檔，例如：

```bash
sudo install -m 600 /dev/null /etc/visioncore-translation.env
sudo nano /etc/visioncore-translation.env
```

填寫 VISIONCORE_TRANSLATION_API_KEY=你的金鑰，不要把金鑰貼到對話或更新包。再執行 sudo systemctl edit aiep，加入：

```ini
[Service]
EnvironmentFile=/etc/visioncore-translation.env
```

然後 sudo systemctl daemon-reload 及 sudo systemctl restart aiep。本機免驗證的相容服务也需提供非空的占位環境值，依服務端要求設定。

英文畫面會請求目前可見事件的譯文，因此舊事件也能補譯；沒有批量重譯整個資料庫。翻譯只發送事件類型及 AI 敘述，這些文字本身仍可能包含敏感資料。選用外部服務時，會傳送至指定服務並按該服務計費；本機服務則需自行部署模型。

## 更新檔案與重啟

更新包 VisionCore_Event_English_Update_20261008.zip 根目錄包含以下六檔，也包含前一版完整中英文介面：

- app/config.py
- app/main.py
- app/event_translation.py（新增）
- static/index.html
- static/wall.html
- static/i18n.js

不包含 config.yaml、資料、憑證、模型或開發工具。沒有新增 Python 第三方依賴。啟動時新增 event_english_cache 表，保存譯文、來源內容雜湊及重試狀態；原 events.description/event_types/raw_payload 不改。

在 VPS /root/VisionCore 上覆蓋前先停止服务並備份此次程式檔及 SQLite 資料庫：

```bash
cd /root/VisionCore
sudo systemctl stop aiep
backup_dir="event-english-backup-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$backup_dir/app" "$backup_dir/static"
cp app/config.py app/main.py "$backup_dir/app/"
if [ -f app/event_translation.py ]; then cp app/event_translation.py "$backup_dir/app/"; fi
cp static/index.html static/wall.html "$backup_dir/static/"
if [ -f static/i18n.js ]; then cp static/i18n.js "$backup_dir/static/"; fi
# 另以原機 storage.db_path 備份 SQLite 主檔及存在的 -wal/-shm；不覆蓋 data/。
unzip -o VisionCore_Event_English_Update_20261008.zip -d /root/VisionCore
sudo systemctl restart aiep
sudo systemctl status aiep --no-pager -l
```

瀏覽器 Ctrl+F5，選 English。未設定服務時只保證已知類型對照；服務啟用後敘述先標示 Translating…，成功後原位更新。失敗仍顯示原文，自動嘗試最多三次；暫時網路／429／5xx 錯誤間隔至少 300 秒。修正服務設定後可點 Retry translation 人工重試，失敗後至少冷卻 300 秒，畫面會提示剩餘時間。修改原文會使舊譯文失效。

回滾時還原此次備份的 config.py、main.py 和 static 三檔並重啟。新增的模組及 cache 表可以保留，舊程式不會使用；不要還原舊資料庫而遺失更新後的事件。若自行啟用過服務，需另停用 translation 設定及不再使用的環境檔。

## 驗證與限制

本次只作本機、模擬服務測試，未部署 VPS、未使用真實翻譯憑證，也未向翻譯商傳送事件。實際模型的延遲、中文理解及翻譯品質需接通後抽查；JSON 格式驗證不能保證語義完全正確。

17 項新增後端測試通過，涵蓋登入／租戶／值班屏範圍、快取、來源變更、去重、錯誤回退、人工重試、損壞快取恢復及 worker 連線清理。既有通知 API 的五項測試均完成其功能斷言，但在 Windows 的 tearDown 因 SQLite 仍被 ASGI thread 開啟而出現 WinError 32，與 LOCAL_HANDOFF_REVIEW.md 的接手基線相同；未記為全部通過。

27 組離線 Chrome 瀏覽器回歸通過，包含原有語言切換／表單／憑證／即時播放器保留，以及事件名稱／AI 敘述英文、原文恢復、類型統計、HTML 轉義、待譯輪詢、過期回應不覆蓋新原文、人工重試與值班屏按鈕結構。已視覺核對概覽、事件詳情及值班屏。所有資料及翻譯回應為測試 fixture；Python／JavaScript 語法檢查通過，更新包六檔內容雜湊與本機原檔一致。

事件通知、同步、原始記錄及 CSV 仍使用來源內容；搜尋仍按來源事件欄位查詢，英文敘述搜尋未加入。值班屏的已保存譯文可離線讀取，新譯文取決於所設定服務是否可用。翻譯完成只更新文字，不切換語言或重建播放器。

開發用 tools/build_i18n_runtime.cjs 只重建共享翻譯 runtime，不會覆蓋現有 HTML。不要以舊版 tools/build_ui_i18n.cjs 的接手快照重建新增功能。
